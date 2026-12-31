import { test } from "node:test";
import assert from "node:assert/strict";
import { handleUpdate } from "../lib/bot.ts";
import { checkPublic, isPublicIp, normalizeUrl, siteId } from "../lib/net.ts";
import { Store } from "../lib/store.ts";
import type { Redis } from "../lib/redis.ts";

function fakeRedis(): Redis & { data: Map<string, any> } {
  const data = new Map<string, any>();
  const h = (k: string) => { if (!data.has(k)) data.set(k, new Map()); return data.get(k) as Map<string, string>; };
  const run = (a: (string | number)[]): any => {
    const [c, k, ...r] = a.map((x, i) => (i ? String(x) : String(x))); const cmd = c.toUpperCase();
    switch (cmd) {
      case "GET": return data.get(k) ?? null;
      case "SET": data.set(k, r[0]); return "OK";
      case "DEL": return data.delete(k) ? 1 : 0;
      case "INCR": data.set(k, String(Number(data.get(k) ?? 0) + 1)); return 1;
      case "HGET": return h(k).get(r[0]) ?? null;
      case "HSET": h(k).set(r[0], r[1]); return 1;
      case "HDEL": return h(k).delete(r[0]) ? 1 : 0;
      case "HLEN": return h(k).size;
      case "HEXISTS": return h(k).has(r[0]) ? 1 : 0;
      case "HINCRBY": h(k).set(r[0], String(Number(h(k).get(r[0]) ?? 0) + Number(r[1]))); return 1;
      case "HGETALL": return [...h(k)].flat();
      case "HMGET": return r.map((f) => h(k).get(f) ?? null);
      case "SADD": { const s = (data.get(k) ?? new Set()) as Set<string>; s.add(r[0]); data.set(k, s); return 1; }
      case "SREM": ((data.get(k) ?? new Set()) as Set<string>).delete(r[0]); return 1;
      case "SCARD": return ((data.get(k) ?? new Set()) as Set<string>).size;
      case "LPUSH": { const l = data.get(k) ?? []; l.unshift(r[0]); data.set(k, l); return l.length; }
      case "LTRIM": data.set(k, (data.get(k) ?? []).slice(0, Number(r[1]) + 1)); return "OK";
      case "LRANGE": return (data.get(k) ?? []).slice(0, Number(r[1]) + 1);
    }
    throw new Error("fake redis: " + cmd);
  };
  return { data, cmd: async (...a) => run(a), pipe: async (cs) => cs.map(run) };
}

function setup(page = `<html><body>${"<a href='/n1'>Notice one</a>".repeat(3)}</body></html>`, status = 200) {
  const redis = fakeRedis();
  const sent: { chat: number; text: string }[] = [];
  const tg: any = { send: async (chat: number, text: string) => { sent.push({ chat, text }); return true; }, edit: async () => true, answer: async () => {}, call: async () => ({}) };
  const fetchImpl: any = async () => new Response(page, { status });
  const store = new Store(redis);
  const d = { store, tg, fetchImpl, resolve: async () => ["93.184.216.34"] };
  const say = (chat: number, text: string) => handleUpdate(d, { message: { chat: { id: chat, type: "private" }, text } });
  return { redis, sent, d, say, store };
}

test("start turns alerts on and registers the user", async () => {
  const t = setup(); await t.say(1, "/start");
  assert.equal((await t.store.getUser(1))?.on, true);
  assert.match(t.sent[0].text, /You are subscribed/);
});

test("adds a site, shows it, and stops at 5 sites per person", async () => {
  const t = setup(); await t.say(1, "/start");
  for (let i = 1; i <= 5; i++) { await t.say(1, `/watch https://site${i}.example/notices Site ${i}`); assert.match(t.sent.at(-1)!.text, /Added/); }
  await t.say(1, "/watch https://site6.example/notices");
  assert.match(t.sent.at(-1)!.text, /up to 5 pages/);
  assert.equal((await t.store.mine(1)).length, 5);
  assert.equal(await t.store.totalPages(), 5);
});

test("a person cannot see another person's pages", async () => {
  const t = setup(); await t.say(1, "/start"); await t.say(2, "/start");
  await t.say(1, "/watch https://secret.example/n Secret");
  await t.say(2, "/sites");
  assert.doesNotMatch(t.sent.at(-1)!.text, /secret\.example/);
  assert.equal((await t.store.mine(2)).length, 0);
});

test("the same page written in different ways is one page", async () => {
  const t = setup(); await t.say(1, "/start"); await t.say(2, "/start");
  await t.say(1, "/watch http://www.same.example/notices One"); await t.say(2, "/watch https://same.example/notices Two");
  assert.equal(await t.store.totalPages(), 1);
  assert.equal((await t.store.mine(1)).length, 1); assert.equal((await t.store.mine(2)).length, 1);
});

test("removing the last owner forgets the page", async () => {
  const t = setup(); await t.say(1, "/start"); await t.say(1, "/watch https://a.example/n");
  await t.say(1, "/unwatch 1");
  assert.equal(await t.store.totalPages(), 0);
});

test("a blocked site (403) is added as pending, a 404 is refused", async () => {
  const blocked = setup("Forbidden", 403); await blocked.say(1, "/start"); await blocked.say(1, "/watch https://b.example/n");
  assert.match(blocked.sent.at(-1)!.text, /Added/); assert.match(blocked.sent.at(-1)!.text, /checker will try/);
  const gone = setup("nope", 404); await gone.say(1, "/start"); await gone.say(1, "/watch https://c.example/n");
  assert.match(gone.sent.at(-1)!.text, /could not open/); assert.equal(await gone.store.totalPages(), 0);
});

test("stop toggle and stop all", async () => {
  const t = setup(); await t.say(1, "/start"); await t.say(1, "/watch https://a.example/n A");
  const [p] = await t.store.mine(1);
  await handleUpdate(t.d, { callback_query: { id: "1", data: "tg:" + p.id, message: { chat: { id: 1, type: "private" }, message_id: 5 } } });
  assert.equal((await t.store.mine(1))[0].paused, true);
  await t.say(1, "/stop"); assert.equal((await t.store.getUser(1))?.on, false);
});

test("the add-a-site button waits for the next message", async () => {
  const t = setup(); await t.say(1, "/start");
  await handleUpdate(t.d, { callback_query: { id: "1", data: "add", message: { chat: { id: 1, type: "private" }, message_id: 5 } } });
  await t.say(1, "d.example/notices");
  assert.match(t.sent.at(-1)!.text, /Added/);
});

test("link and id helpers", async () => {
  assert.equal(normalizeUrl("example.gov.in/notices"), "https://example.gov.in/notices");
  assert.throws(() => normalizeUrl("hello world"));
  assert.equal(normalizeUrl("http://WWW.Example.gov.in/notices"), normalizeUrl("https://example.gov.in/notices"));
  assert.equal(normalizeUrl("https://example.gov.in/a?p=1"), "https://example.gov.in/a?p=1");   // path and query are kept
  assert.equal(siteId("https://example.gov.in/notices"), "u" + (await import("node:crypto")).createHash("sha1").update("https://example.gov.in/notices").digest("hex").slice(0, 10));
  for (const ip of ["127.0.0.1", "10.1.2.3", "169.254.169.254", "192.168.0.5", "::1", "fd00::1", "::ffff:10.0.0.1"]) assert.equal(isPublicIp(ip), false, ip);
  assert.equal(isPublicIp("93.184.216.34"), true);
  await assert.rejects(checkPublic("http://localhost/x", async () => ["127.0.0.1"]), /public/);
  await assert.rejects(checkPublic("https://a.example:8080/x", async () => ["93.184.216.34"]), /normal web links/);
});
