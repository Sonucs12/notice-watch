import { createHash } from "node:crypto";
import { lookup } from "node:dns/promises";
import { BlockList, isIP } from "node:net";

export const UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 NoticeWatch/1.0";

export function normalizeUrl(raw: string): string {
  raw = raw.trim().replace(/^<|>$/g, "");
  if (!raw || /\s/.test(raw)) throw new Error("send one link");
  if (raw.length > 300) throw new Error("that link is too long");
  if (!raw.includes("://")) raw = "https://" + raw;
  let u: URL;
  try {
    u = new URL(raw);
  } catch {
    throw new Error("that does not look like a website link");
  }
  if (!["http:", "https:"].includes(u.protocol) || !u.hostname.includes(".")) throw new Error("that does not look like a website link");
  u.hash = "";
  u.protocol = "https:";                       // http and https are the same page
  u.hostname = u.hostname.replace(/^www\./, ""); // www.site.in and site.in are the same page
  if (u.port === "80" || u.port === "443") u.port = "";
  if (!u.pathname) u.pathname = "/";
  return u.toString();
}

// Same id as the Python checker: "u" + first 10 hex chars of sha1(url)
export function siteId(url: string): string {
  return "u" + createHash("sha1").update(url, "utf8").digest("hex").slice(0, 10);
}

const blocked = new BlockList();
for (const [net, bits] of [["0.0.0.0", 8], ["10.0.0.0", 8], ["100.64.0.0", 10], ["127.0.0.0", 8], ["169.254.0.0", 16], ["172.16.0.0", 12],
  ["192.0.0.0", 24], ["192.0.2.0", 24], ["192.168.0.0", 16], ["198.18.0.0", 15], ["198.51.100.0", 24], ["203.0.113.0", 24], ["224.0.0.0", 4], ["240.0.0.0", 4]] as [string, number][])
  blocked.addSubnet(net, bits, "ipv4");
for (const [net, bits] of [["::", 128], ["::1", 128], ["fc00::", 7], ["fe80::", 10], ["ff00::", 8], ["2001:db8::", 32], ["64:ff9b::", 96]] as [string, number][])
  blocked.addSubnet(net, bits, "ipv6");

export function isPublicIp(ip: string): boolean {
  const v = isIP(ip);
  if (!v) return false;
  const mapped = ip.toLowerCase().match(/^::ffff:(\d+\.\d+\.\d+\.\d+)$/);
  if (mapped) return isPublicIp(mapped[1]);
  return !blocked.check(ip, v === 4 ? "ipv4" : "ipv6");
}

export type Resolver = (host: string) => Promise<string[]>;
const defaultResolver: Resolver = async (host) => (await lookup(host, { all: true })).map((a) => a.address);

// Throws an Error with a friendly reason unless the link points to a public website.
export async function checkPublic(url: string, resolve: Resolver = defaultResolver): Promise<void> {
  let u: URL;
  try {
    u = new URL(url);
  } catch {
    throw new Error("that is not a web link");
  }
  if (!["http:", "https:"].includes(u.protocol) || !u.hostname) throw new Error("that is not a web link");
  if (u.username || u.password) throw new Error("the link must not contain a login");
  if (u.port && !["80", "443"].includes(u.port)) throw new Error("only normal web links are allowed");
  const host = u.hostname.replace(/^\[|\]$/g, "");
  let addrs: string[];
  if (isIP(host)) addrs = [host];
  else {
    try {
      addrs = await resolve(host);
    } catch {
      throw new Error("that website name was not found");
    }
  }
  if (!addrs.length || addrs.some((a) => !isPublicIp(a))) throw new Error("that is not a public website");
}

export type Page = { status: number; body: string; error?: string };

// Opens a page like the checker does: every redirect hop is checked again, 10 s, at most 1 MB.
export async function fetchPage(url: string, o: { fetchImpl?: typeof fetch; resolve?: Resolver; timeoutMs?: number } = {}): Promise<Page> {
  const f = o.fetchImpl ?? fetch;
  let current = url;
  for (let hop = 0; hop < 6; hop++) {
    await checkPublic(current, o.resolve);
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), o.timeoutMs ?? 10000);
    try {
      const res = await f(current, { redirect: "manual", signal: ctl.signal, headers: { "User-Agent": UA, Accept: "text/html,application/xhtml+xml,*/*;q=0.8" }, cache: "no-store" });
      if ([301, 302, 303, 307, 308].includes(res.status)) {
        const loc = res.headers.get("location");
        if (!loc) return { status: res.status, body: "" };
        current = new URL(loc, current).toString();
        continue;
      }
      const reader = res.body?.getReader();
      let body = "";
      if (reader) {
        const dec = new TextDecoder();
        let size = 0;
        while (size < 1024 * 1024) {
          const { done, value } = await reader.read();
          if (done) break;
          size += value.length;
          body += dec.decode(value, { stream: true });
        }
        reader.cancel().catch(() => {});
      }
      return { status: res.status, body };
    } finally {
      clearTimeout(timer);
    }
  }
  throw new Error("the website sends me around in circles");
}

export function countLinks(body: string): number {
  return (body.match(/<a\s[^>]*href\s*=\s*["'][^"'#][^"']*["']/gi) ?? []).length;
}

export function looksJsPage(body: string): boolean {
  const text = body.replace(/<(script|style|noscript)[\s\S]*?<\/\1>|<[^>]+>/gi, " ").replace(/\s+/g, " ").trim();
  return /enable javascript|javascript is (required|disabled)|<noscript|id=["'](root|app|__next|__nuxt)["']|<app-root/i.test(body) || (text.length < 400 && /<script/i.test(body));
}
