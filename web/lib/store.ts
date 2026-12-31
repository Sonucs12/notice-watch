import { pairs, parse, type Redis } from "./redis.ts";

export const MAX_USER_SITES = 5;
export const MAX_USER_PAGES = 40;
export const AWAIT_SECONDS = 600;
export const CLEAN_AFTER_MS = 10 * 60 * 1000;   // chat messages older than this are removed the next time the person writes

export type User = { on: boolean; first: number; last: number };
export type Mine = { name: string; paused?: boolean; added: number };
export type PageRec = { id: string; url: string; name: string; pending: boolean; added: number };
export type Common = { id: string; name: string; url: string; view?: string };
export type LogEvent = { t: number; src: "bot" | "worker"; type: string; msg: string; chat?: number };

const day = (t = Date.now()) => new Date(t + 5.5 * 3600e3).toISOString().slice(0, 10); // India date

export class Store {
  r: Redis;
  now: () => number;
  constructor(r: Redis, now: () => number = Date.now) {
    this.r = r;
    this.now = now;
  }

  bump() { return this.r.cmd("INCR", "nw:rev"); }

  async getUser(chat: number): Promise<User | null> {
    return parse<User | null>(await this.r.cmd("HGET", "nw:users", chat), null);
  }
  async touch(chat: number): Promise<User> {
    const t = this.now();
    const u = (await this.getUser(chat)) ?? { on: false, first: t, last: t };
    u.last = t;
    await this.r.pipe([["HSET", "nw:users", chat, JSON.stringify(u)], ["HINCRBY", "nw:stats", "msgs_total", 1], ["HSET", "nw:stats", "webhook_last", t]]);
    return u;
  }
  async setOn(chat: number, on: boolean) {
    const t = this.now();
    const u = (await this.getUser(chat)) ?? { on, first: t, last: t };
    u.on = on;
    await this.r.pipe([["HSET", "nw:users", chat, JSON.stringify(u)], ["INCR", "nw:rev"]]);
  }
  async isOn(chat: number) { return !!(await this.getUser(chat))?.on; }

  async mine(chat: number): Promise<({ id: string; url: string } & Mine)[]> {
    const my = pairs(await this.r.cmd("HGETALL", `nw:my:${chat}`));
    const ids = Object.keys(my);
    if (!ids.length) return [];
    const recs = (await this.r.cmd("HMGET", "nw:pages", ...ids)) as (string | null)[];
    return ids.map((id, i) => ({ id, url: parse<PageRec | null>(recs[i], null)?.url ?? "", ...parse<Mine>(my[id], { name: id, added: 0 }) }))
      .sort((a, b) => a.added - b.added);
  }
  async common(): Promise<Common[]> { return parse<Common[]>(await this.r.cmd("GET", "nw:common"), []); }

  async setPaused(chat: number, id: string) {
    const cur = parse<Mine | null>(await this.r.cmd("HGET", `nw:my:${chat}`, id), null);
    if (!cur) return;
    cur.paused = !cur.paused;
    await this.r.pipe([["HSET", `nw:my:${chat}`, id, JSON.stringify(cur)], ["INCR", "nw:rev"]]);
  }

  async totalPages(): Promise<number> { return Number(await this.r.cmd("HLEN", "nw:pages")) || 0; }
  async hasPage(id: string): Promise<boolean> { return !!(await this.r.cmd("HEXISTS", "nw:pages", id)); }

  async addPage(chat: number, rec: { id: string; url: string; name: string; pending: boolean }, myName: string) {
    const t = this.now();
    const exists = await this.hasPage(rec.id);
    const cmds: (string | number)[][] = [];
    if (!exists) cmds.push(["HSET", "nw:pages", rec.id, JSON.stringify({ ...rec, added: t })]);
    cmds.push(["SADD", `nw:owners:${rec.id}`, chat], ["HSET", `nw:my:${chat}`, rec.id, JSON.stringify({ name: myName, added: t })], ["INCR", "nw:rev"]);
    await this.r.pipe(cmds);
  }

  // Removes one of a person's pages. When nobody else watches it, forgets it completely.
  async removePage(chat: number, id: string) {
    await this.r.pipe([["HDEL", `nw:my:${chat}`, id], ["SREM", `nw:owners:${id}`, chat]]);
    if (!Number(await this.r.cmd("SCARD", `nw:owners:${id}`))) {
      await this.r.pipe([["HDEL", "nw:pages", id], ["DEL", `nw:seen:${id}`], ["HDEL", "nw:health", id], ["DEL", `nw:owners:${id}`]]);
    }
    await this.bump();
  }

  async setAwaiting(chat: number, on: boolean) {
    if (on) await this.r.cmd("SET", `nw:await:${chat}`, "1", "EX", AWAIT_SECONDS);
    else await this.r.cmd("DEL", `nw:await:${chat}`);
  }
  async isAwaiting(chat: number) { return !!(await this.r.cmd("GET", `nw:await:${chat}`)); }

  async log(type: string, msg: string, chat?: number) {
    const ev: LogEvent = { t: this.now(), src: "bot", type, msg, ...(chat ? { chat } : {}) };
    await this.r.pipe([["LPUSH", "nw:log", JSON.stringify(ev)], ["LTRIM", "nw:log", 0, 299]]);
  }

  // Messages in a private chat (the person's and the bot's replies, not the alerts) that can be cleaned later.
  async trackMessages(chat: number, ids: number[]) {
    if (!ids.length) return;
    const t = this.now();
    await this.r.pipe([["RPUSH", `nw:msgs:${chat}`, ...ids.map((i) => `${t}:${i}`)], ["LTRIM", `nw:msgs:${chat}`, -300, -1], ["EXPIRE", `nw:msgs:${chat}`, 172800]]);
  }
  // Takes the tracked messages out of the list: the old ones (or all of them) are returned so the caller can delete them.
  async takeMessages(chat: number, all: boolean, keep?: number): Promise<number[]> {
    const rows = ((await this.r.cmd("LRANGE", `nw:msgs:${chat}`, 0, -1)) as string[]) ?? [];
    const limit = this.now() - CLEAN_AFTER_MS;
    let n = 0;
    const ids: number[] = [];
    for (const row of rows) {
      const [t, id] = row.split(":").map(Number);
      if (!all && t > limit) break;
      n++;
      if (id !== keep) ids.push(id);
    }
    if (n) await this.r.cmd("LTRIM", `nw:msgs:${chat}`, n, -1);
    return ids;
  }

  async worker(): Promise<Record<string, string>> { return pairs(await this.r.cmd("HGETALL", "nw:worker")); }
}
export { day };
