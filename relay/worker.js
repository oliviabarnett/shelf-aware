export { RelayInbox } from "./inbox.js";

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
      return env.RELAY_INBOX.getByName("shelf-aware").fetch(
        "https://inbox/captures/" + id, { method: "PUT", body },
      );
    }
    if (request.method === "GET" || (object && request.method === "DELETE")) {
      const path = object ? "captures/" + object[1] : "captures";
      return env.RELAY_INBOX.getByName("shelf-aware").fetch(
        "https://inbox/" + path + url.search, { method: request.method },
      );
    }
    return reply("Method not allowed", 405);
  },
};
