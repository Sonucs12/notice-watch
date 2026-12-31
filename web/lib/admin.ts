import { createHmac, timingSafeEqual } from "node:crypto";
import { pairs, parse, type Redis } from "./redis.ts";

const COOKIE = "nw_admin";
const WEEK = 7 * 24 * 3600;

const sign = (exp: number) => createHmac("sha256", process.env.ADMIN_PASSWORD ?? "").update("nw-admin:" + exp).digest("hex");
const same = (a: string, b: string) => a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));

export function checkPassword(given: string): boolean {
  const real = process.env.ADMIN_PASSWORD ?? "";
  if (!real) return false;
  const a = createHmac("sha256", "pw").update(given).digest("hex"), b = createHmac("sha256", "pw").update(real).digest("hex");
  return same(a, b);
}
export function makeCookie(): string {
  const exp = Math.floor(Date.now() / 1000) + WEEK;
  return `${COOKIE}=${exp}.${sign(exp)}; Path=/; Max-Age=${WEEK}; HttpOnly; Secure; SameSite=Strict`;
}
export const clearCookie = () => `${COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Strict`;
export function isAdmin(req: Request): boolean {
  if (!process.env.ADMIN_PASSWORD) return false;
  const m = (req.headers.get("cookie") ?? "").match(new RegExp(`${COOKIE}=(\\d+)\\.([0-9a-f]+)`));
  if (!m) return false;
  return Number(m[1]) > Date.now() / 1000 && same(m[2], sign(Number(m[1])));
}

// Everything the dashboard shows, with few Redis commands.
export async function dashboardData(r: Redis, tgInfo: () => Promise<any>) {
  const t0 = Date.now();
  const [users, pages, health, workerFlat, stats, log, common] = await r.pipe([
    ["HGETALL", "nw:users"], ["HGETALL", "nw:pages"], ["HGETALL", "nw:health"], ["HGETALL", "nw:worker"], ["HGETALL", "nw:stats"],
    ["LRANGE", "nw:log", 0, 49], ["GET", "nw:common"],
  ]);
  const U = pairs(users), P = pairs(pages), H = pairs(health), W = pairs(workerFlat), S = pairs(stats);
  const userList = Object.entries(U).map(([id, v]) => ({ id, ...parse<{ on: boolean; first: number; last: number }>(v, { on: false, first: 0, last: 0 }) }))
    .sort((a, b) => b.last - a.last);
  const shown = userList.slice(0, 200);
  const mine = shown.length ? await r.pipe(shown.map((u) => ["HGETALL", `nw:my:${u.id}`])) : [];
  const pageRecs = Object.fromEntries(Object.entries(P).map(([id, v]) => [id, parse<any>(v, {})]));
  const users2 = shown.map((u, i) => {
    const m = pairs(mine[i]);
    return {
      id: "…" + u.id.slice(-4), on: u.on, first: u.first, last: u.last,
      sites: Object.entries(m).map(([sid, v]) => ({ name: parse<any>(v, {}).name, paused: !!parse<any>(v, {}).paused, url: pageRecs[sid]?.url ?? "" })),
    };
  });
  const now = Date.now();
  const today = new Date(now + 5.5 * 3600e3).toISOString().slice(0, 10);
  const sites = Object.values(H).map((v) => parse<any>(v, null)).filter(Boolean);
  const tg = await tgInfo().catch(() => null);
  return {
    now, redisMs: Date.now() - t0,
    telegram: tg,
    worker: { ...W, checking: parse<any[]>(W.checking, []) },
    webhookLast: Number(S.webhook_last) || null,
    counts: {
      users: userList.length, on: userList.filter((u) => u.on).length,
      active1h: userList.filter((u) => now - u.last < 3600e3).length, active24h: userList.filter((u) => now - u.last < 86400e3).length,
      newToday: userList.filter((u) => new Date(u.first + 5.5 * 3600e3).toISOString().slice(0, 10) === today).length,
      alertsTotal: Number(S.alerts_total) || 0, alertsToday: Number(S["alerts_" + today]) || 0, msgsTotal: Number(S.msgs_total) || 0,
      common: parse<any[]>(common, []).length, added: Object.keys(P).length, maxAdded: 40,
    },
    sites, users: users2, log: (log as string[]).map((l) => parse<any>(l, null)).filter(Boolean),
  };
}
