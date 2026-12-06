import assert from "node:assert/strict";
import test from "node:test";
import { RelayInbox } from "../relay/inbox.js";

// Use a spy bucket to distinguish a rejected request from a rejected request
// that still spent an R2 operation. Wrangler exercises the real bindings separately.
function fixture() {
  const state = new Map();
  const objects = new Map();
  const calls = [];
  const bucket = {
    list({ prefix, limit }) {
      calls.push("list");
      const keys = [...objects.keys()].filter(key => key.startsWith(prefix)).sort();
      return { objects: keys.slice(0, limit).map(key => ({ key })), truncated: keys.length > limit };
    },
    head(key) { calls.push("head"); return objects.has(key) ? { key } : null; },
    put(key, body) { calls.push("put"); objects.set(key, body); },
    get(key) { calls.push("get"); return objects.has(key) ? { body: objects.get(key) } : null; },
    delete(key) { calls.push("delete"); objects.delete(key); },
  };
  const storage = { get: key => state.get(key), put: (key, value) => state.set(key, value) };
  function restart() {
    const inbox = new RelayInbox({ storage, blockConcurrencyWhile: run => run() }, { INBOX: bucket });
    return (method, id = "") => inbox.fetch(new Request("https://inbox/captures" + (id && "/" + id), {
      method, body: method === "PUT" ? "test data" : undefined,
    }));
  }
  return { state, objects, calls, storage, bucket, restart };
}

test("persistently charge every R2 attempt, including failed calls, and reset on a new UTC day", async () => {
  const { state, calls, bucket, restart } = fixture();
  const today = Math.floor(Date.now() / 86_400_000);
  state.set("r2-usage", { day: today, used: 9_993 });
  const request = restart();
  assert.equal((await request("PUT", "a")).status, 201);  // list + put
  assert.equal((await request("PUT", "a")).status, 201);  // duplicate, list only
  assert.equal((await request("GET")).status, 200);
  assert.equal((await request("GET", "a")).status, 200);
  assert.equal((await request("DELETE", "a")).status, 204);
  bucket.get = () => { calls.push("failed-get"); throw Error("unavailable"); };
  assert.equal((await request("GET", "a")).status, 503);

  for (const [method, id] of [["PUT", "b"], ["GET", ""], ["GET", "a"], ["DELETE", "a"]]) {
    const response = await restart()(method, id);
    assert.equal(response.status, 429);
    assert.ok(Number(response.headers.get("Retry-After")) > 0);
  }
  assert.deepEqual(calls, ["list", "put", "list", "list", "get", "delete", "failed-get"]);
  state.set("r2-usage", { day: today - 1, used: 10_000 });
  assert.equal((await restart()("GET")).status, 200);
  assert.deepEqual(state.get("r2-usage"), { day: today, used: 1 });
});

test("a failed counter write blocks R2, and an upload needs a second credit to write", async () => {
  const { state, objects, calls, storage, restart } = fixture();
  state.set("r2-usage", { day: Math.floor(Date.now() / 86_400_000), used: 9_999 });
  assert.equal((await restart()("PUT", "one")).status, 429);
  assert.deepEqual(calls, ["list"]);
  assert.equal(objects.size, 0);

  state.clear();
  storage.put = () => { throw Error("counter unavailable"); };
  assert.equal((await restart()("GET")).status, 503);
  assert.deepEqual(calls, ["list"]);
});

test("an uncertain PUT keeps its slot across restarts and the retry can recover it", async () => {
  const { objects, bucket, restart } = fixture();
  for (let i = 0; i < 249; i++) objects.set("captures/" + i, "old");
  const put = bucket.put;
  bucket.put = () => { throw Error("lost connection to R2"); };
  assert.equal((await restart()("PUT", "a")).status, 503);
  bucket.put = put;
  assert.equal((await restart()("PUT", "b")).status, 429);
  assert.equal((await restart()("PUT", "a")).status, 201);
  assert.equal((await restart()("PUT", "a")).status, 201);
  assert.equal((await restart()("DELETE", "a")).status, 204);
  assert.equal((await restart()("PUT", "b")).status, 201);
  assert.equal(objects.size, 250);
});
