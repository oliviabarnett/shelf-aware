const collection = "/v1/captures";
const objectPath = /^\/v1\/captures\/([a-f0-9]{64})$/;
const maxBytes = 2 * 1024 * 1024;
const headers = { "Cache-Control": "no-store" };

function reply(message, status) {
  return new Response(message, { status, headers });
}

function validCapture(capture) {
  if (capture?.version !== 1 || !["left", "right"].includes(capture.inside)) return false;
  if (typeof capture.captured_at !== "string" ||
      !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(capture.captured_at)) return false;
  const date = new Date(capture.captured_at);
  if (!Number.isFinite(date.getTime()) ||
      date.toISOString().replace(".000Z", "Z") !== capture.captured_at) return false;
  if (!Array.isArray(capture.frames) || capture.frames.length < 3 || capture.frames.length > 30) return false;
  return capture.frames.every(frame => {
    if (typeof frame !== "string" || !frame.startsWith("/9j/") ||
        frame.length > 256 * 1024 || frame.length % 4 !== 0) return false;
    const jpeg = atob(frame);
    return jpeg.endsWith("\xff\xd9");
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const object = objectPath.exec(url.pathname);
    if (!object && url.pathname !== collection) return reply("Unknown path", 404);
    if (!env.UPLOAD_TOKEN || !env.SYNC_TOKEN || env.SYNC_TOKEN === env.UPLOAD_TOKEN) {
      return reply("Configure two distinct relay secrets", 503);
    }
    const upload = !object && request.method === "POST";
    const token = upload ? env.UPLOAD_TOKEN : env.SYNC_TOKEN;
    if (request.headers.get("Authorization") !== "Bearer " + token) return reply("Unauthorized", 401);

    if (upload) {
      const length = Number(request.headers.get("Content-Length"));
      if (!Number.isInteger(length) || length < 1) return reply("Content-Length required", 411);
      if (length > maxBytes) return reply("Capture too large", 413);
      const body = await request.arrayBuffer();
      if (body.byteLength !== length) return reply("Incomplete capture", 400);
      try {
        if (!validCapture(JSON.parse(new TextDecoder().decode(body)))) return reply("Invalid capture", 400);
      } catch {
        return reply("Invalid capture", 400);
      }
      const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", body));
      const id = Array.from(hash, b => b.toString(16).padStart(2, "0")).join("");
      // Identical retries write identical bytes, even after a lost response.
      await env.INBOX.put("captures/" + id, body);
      return Response.json({ id }, { status: 201, headers });
    }
    if (!object && request.method === "GET") {
      const page = await env.INBOX.list({
        prefix: "captures/", limit: 50, cursor: url.searchParams.get("cursor") || undefined,
      });
      return Response.json({
        ids: page.objects.map(obj => obj.key.slice("captures/".length)),
        cursor: page.truncated ? page.cursor : null,
      }, { headers });
    }
    if (object && request.method === "GET") {
      const saved = await env.INBOX.get("captures/" + object[1]);
      if (!saved) return reply("Capture not found", 404);
      return new Response(saved.body, { headers: { ...headers, "Content-Type": "application/json" } });
    }
    if (object && request.method === "DELETE") {
      await env.INBOX.delete("captures/" + object[1]);
      return reply(null, 204);
    }
    return reply("Method not allowed", 405);
  },
};
