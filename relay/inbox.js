// All authenticated clients share this Durable Object. Reserve each R2 operation
// in durable storage before sending it, including operations that may fail.
const dailyLimit = 10_000;
const inboxLimit = 250;
const dayMs = 86_400_000;
const headers = { "Cache-Control": "no-store" };

function pause(message, seconds, status = 429) {
  return new Response(message, { status, headers: {
    "Cache-Control": "no-store", "Retry-After": String(seconds),
  } });
}

class DailyLimit extends Error {}

export class RelayInbox {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.storage = ctx.storage;
    this.bucket = env.INBOX;
  }

  async reserveOperation() {
    const today = Math.floor(Date.now() / dayMs);
    const previous = await this.storage.get("r2-usage");
    const used = previous?.day === today ? previous.used : 0;
    if (used >= dailyLimit) throw new DailyLimit();
    await this.storage.put("r2-usage", { day: today, used: used + 1 });
  }

  async upload(key, request) {
    await this.reserveOperation();
    const page = await this.bucket.list({ prefix: "captures/", limit: inboxLimit });
    const occupied = new Set(page.objects.map(object => object.key));
    const reservedKeys = await this.storage.get("pending-puts") ?? [];
    const pending = reservedKeys.filter(reserved => !occupied.has(reserved));
    if (pending.length !== reservedKeys.length) await this.storage.put("pending-puts", pending);
    const received = () => Response.json({ id: key.slice("captures/".length) }, { status: 201, headers });
    if (occupied.has(key)) return received();

    // Account for a PUT whose result was lost during a restart. Retrying the
    // same capture reuses its reservation even if the inbox subsequently fills.
    for (const reserved of pending) occupied.add(reserved);
    if (!pending.includes(key) && (page.truncated || occupied.size >= inboxLimit)) {
      // An older installation may already contain more than one page.
      if (page.truncated) {
        await this.reserveOperation();
        if (await this.bucket.head(key)) return received();
      }
      return pause("Inbox full. Waiting for pickup.", 60);
    }

    const body = await request.arrayBuffer();
    await this.reserveOperation();
    if (!pending.includes(key)) await this.storage.put("pending-puts", [...pending, key]);
    await this.bucket.put(key, body);
    await this.storage.put("pending-puts", pending.filter(reserved => reserved !== key));
    return received();
  }

  fetch(request) {
    // Serialize the capacity check and PUT, including across different clients.
    return this.ctx.blockConcurrencyWhile(async () => {
      try {
        const url = new URL(request.url);
        const key = url.pathname.slice(1);
        if (request.method === "PUT") return await this.upload(key, request);

        await this.reserveOperation();
        if (request.method === "DELETE") {
          await this.bucket.delete(key);
          return new Response(null, { status: 204, headers });
        }
        if (key === "captures") {
          const page = await this.bucket.list({
            prefix: "captures/", limit: 50, cursor: url.searchParams.get("cursor") || undefined,
          });
          return Response.json({
            ids: page.objects.map(object => object.key.slice("captures/".length)),
            cursor: page.truncated ? page.cursor : null,
          }, { headers });
        }
        const saved = await this.bucket.get(key);
        if (!saved) return new Response("Capture not found", { status: 404, headers });
        // Sync can pick up an interrupted upload before the camera retries it.
        const pending = await this.storage.get("pending-puts") ?? [];
        if (pending.includes(key)) await this.storage.put("pending-puts", pending.filter(id => id !== key));
        return new Response(saved.body, { headers: { ...headers, "Content-Type": "application/json" } });
      } catch (error) {
        if (error instanceof DailyLimit) {
          return pause("Daily relay limit reached.", Math.ceil((dayMs - Date.now() % dayMs) / 1000));
        }
        console.error("Inbox operation failed:", error.name);
        return pause("Inbox unavailable.", 60, 503);
      }
    });
  }
}
