import { countLinks, fetchPage, looksJsPage, normalizeUrl, siteId, type Resolver } from "./net.ts";
import { MAX_USER_PAGES, MAX_USER_SITES, Store } from "./store.ts";
import { addScreen, btn, esc, kb, intro, menu, screen, watchedPageLink, STOPPED, STOPPED_KB, BACK, type View } from "./screens.ts";
import type { Tg } from "./telegram.ts";

export type Deps = { store: Store; tg: Tg; fetchImpl?: typeof fetch; resolve?: Resolver };

async function view(d: Deps, chat: number): Promise<View> {
  const [user, mine, common, worker] = await Promise.all([d.store.getUser(chat), d.store.mine(chat), d.store.common(), d.store.worker()]);
  return { on: !!user?.on, mine, common, lastCheck: worker.last_check ? Number(worker.last_check) : null, now: d.store.now() };
}

const canon = (u: string) => { try { return normalizeUrl(u).replace(/\/+$/, "").toLowerCase(); } catch { return u.replace(/\/+$/, "").toLowerCase(); } };
const sameUrl = (a: string, b: string) => canon(a) === canon(b);

// Adds a page for one person. Returns the reply text (starts with ✅ when it worked).
export async function addPage(d: Deps, chat: number, arg: string): Promise<string> {
  if (!(await d.store.isOn(chat))) return "Send /start first, then add your page.";
  if (!arg.trim()) return "Send the link after the command, like this:\n<code>/watch https://example.gov.in/notices</code>\n\nSend /guide for the full steps.";
  const [link, ...rest] = arg.trim().split(/\s+/);
  let url: string;
  try {
    url = normalizeUrl(link);
  } catch (e) {
    return `❌ ${esc((e as Error).message)}. Example:\n<code>/watch https://example.gov.in/notices</code>`;
  }
  const id = siteId(url);
  const [mine, common] = await Promise.all([d.store.mine(chat), d.store.common()]);
  if (mine.some((p) => p.id === id)) return "You already watch this page. Send /sites to see your list.";
  if (common.some((s) => sameUrl(s.url, url))) return "I already watch this page for everyone, so you will get its alerts. Send /sites to see the list.";
  if (mine.length >= MAX_USER_SITES) return `You can add up to ${MAX_USER_SITES} pages. Remove one first with /unwatch 1 (see /sites).`;
  if (!(await d.store.hasPage(id)) && (await d.store.totalPages()) >= MAX_USER_PAGES) return "The bot has too many added pages right now, so I cannot add more. Please try again later.";
  const name = rest.join(" ").replace(/[^\P{C}]/gu, "").trim().slice(0, 40) || new URL(url).hostname.replace(/^www\./, "");

  let pending = false, found = 0, note = "";
  try {
    const page = await fetchPage(url, { fetchImpl: d.fetchImpl, resolve: d.resolve });
    if ([404, 410].includes(page.status)) throw new Error(`the website answered with error ${page.status}`);
    if (page.status >= 400) { pending = true; note = `the website answered with error ${page.status} when I tried from here`; }
    else {
      found = countLinks(page.body);
      if (!found) {
        if (looksJsPage(page.body)) { pending = true; note = "this page loads its list with JavaScript"; }
        else throw new Error("the page has no links I can read (it may need a login)");
      }
    }
  } catch (e) {
    const m = (e as Error).message;
    const known = /not found|not a public|not a web|login|normal web links|round|error 4|no links/i.test(m);
    if (!known) { pending = true; note = "I could not open it from here (it did not answer in time)"; }
    else {
      await d.store.log("add_rejected", `${new URL(url).hostname}: ${m}`, chat);
      return `❌ I could not open that page: ${esc(m)}.\nCheck the link, or try the notice list page. Send /guide for help.`;
    }
  }
  await d.store.addPage(chat, { id, url, name, pending }, name);
  await d.store.log("site_added", `${name} (${new URL(url).hostname})${pending ? " - pending" : ""}`, chat);
  const added = `✅ <b>Added:</b> ${watchedPageLink(name, url)}`;
  if (pending)
    return `${added}\n⏳ ${esc(note)}. My checker will try within a few minutes and message you whether it works.\nOnly you can see this page. Send /sites to see your list.`;
  return `${added}\nI found ${found} links there now. My checker remembers them in its next check (within a few minutes). From then on I message you only when a <b>NEW</b> link appears (checked every minute).\nOnly you can see this page. Send /sites to see your list.`;
}

export async function removePages(d: Deps, chat: number, arg: string): Promise<string> {
  const mine = await d.store.mine(chat);
  arg = arg.trim().toLowerCase();
  if (!mine.length) return "You have no pages of your own. Send /guide to see how to add one.";
  let gone: typeof mine;
  if (arg === "all") gone = mine;
  else if (/^\d+$/.test(arg) && +arg >= 1 && +arg <= mine.length) gone = [mine[+arg - 1]];
  else return "Send the number of the page, like <code>/unwatch 1</code>. Send /sites to see the numbers.";
  for (const p of gone) await d.store.removePage(chat, p.id);
  await d.store.log("site_removed", gone.map((p) => p.name).join(", "), chat);
  return "Removed: " + gone.map((p) => esc(p.name)).join(", ");
}

async function addAndReply(d: Deps, chat: number, text: string) {
  const reply = await addPage(d, chat, text);
  if (reply.startsWith("✅")) {
    await d.store.setAwaiting(chat, false);
    await d.tg.send(chat, reply, kb([btn("➕ Add another", "add"), btn("📋 My sites", "mine")], [BACK]));
  } else if (await d.store.isAwaiting(chat)) await d.tg.send(chat, reply + "\n\n👉 Send another link to try again, or tap Cancel.", kb([btn("❌ Cancel", "cancel")]));
  else await d.tg.send(chat, reply, kb([btn("➕ Add a site", "add"), BACK]));
}

async function handleButton(d: Deps, q: any) {
  const m = q.message ?? {};
  const chat: number | undefined = m.chat?.id, mid: number | undefined = m.message_id;
  const data = String(q.data ?? "");
  await d.tg.answer(q.id);
  if (chat === undefined || mid === undefined || (m.chat?.type ?? "private") !== "private") return;
  await d.store.touch(chat);
  const show = async (name: string) => {
    const s = screen(name, await view(d, chat));
    if (s && !(await d.tg.edit(chat, mid, s[0], s[1]))) await d.tg.send(chat, s[0], s[1]);
  };
  if (["start", "stop", "stopall", "menu", "mine", "common", "status", "guide", "help", "cancel", "clean"].includes(data) || data.startsWith("tg:")) await d.store.setAwaiting(chat, false);
  if (data === "start") { await d.store.setOn(chat, true); await d.store.log("joined", "alerts on", chat); await show("menu"); }
  else if (data === "stop") await show("stop");
  else if (data.startsWith("tg:")) { await d.store.setPaused(chat, data.slice(3)); await show("stop"); }
  else if (data === "stopall") {
    await d.store.setOn(chat, false);
    await d.store.log("stopped", "all alerts off", chat);
    if (!(await d.tg.edit(chat, mid, STOPPED, STOPPED_KB))) await d.tg.send(chat, STOPPED, STOPPED_KB);
  } else if (data === "clean") {
    const ids = await d.store.takeMessages(chat, true);
    await deleteMessages(d, chat, [...ids, mid]);
    await d.tg.send(chat, "🧹 <b>Chat cleaned.</b> Your notice alerts are kept.", kb([BACK]));
  } else if (data === "cancel") await show("menu");
  else if (data === "add") {
    if (!(await d.store.isOn(chat))) { await d.tg.send(chat, "👉 First turn on alerts, then add your site.", kb([btn("🔔 Turn on alerts", "start")])); return; }
    await d.store.setAwaiting(chat, true);
    await d.tg.send(chat, ...addScreen());
  } else if (data.startsWith("rm:")) {
    const mine = await d.store.mine(chat);
    const i = mine.findIndex((p) => p.id === data.slice(3));
    if (i >= 0) await removePages(d, chat, String(i + 1));
    await show("mine");
  } else await show(data);
}

// Deletes messages in groups of 100 (Telegram's limit). Messages that are already gone are skipped by Telegram.
async function deleteMessages(d: Deps, chat: number, ids: number[]) {
  for (let i = 0; i < ids.length; i += 100) await d.tg.call("deleteMessages", { chat_id: chat, message_ids: ids.slice(i, i + 100) });
}

// No timer is needed: old messages are removed the next time the person writes or taps, and every message of this
// visit is remembered so it can be removed later. Alerts are never remembered, so they stay.
export async function handleUpdate(d: Deps, upd: any) {
  const q = upd.callback_query, m = q ? q.message : upd.message;
  const chat: number | undefined = m?.chat?.id;
  if (chat === undefined || (m.chat?.type ?? "private") !== "private") return route(d, upd);
  const incoming: number | undefined = q ? undefined : m.message_id;
  let removed = false;
  try {
    await deleteMessages(d, chat, await d.store.takeMessages(chat, false, q ? m.message_id : undefined));
    removed = await route(d, upd, incoming);
  } finally {
    const ids = [...(removed || incoming === undefined ? [] : [incoming]), ...(d.tg.sentIds ?? [])];
    await d.store.trackMessages(chat, ids).catch(() => {});
  }
}

const GREETING = /^(hi+|hii+|hello+|helo|hlo|hey+|heyy+|namaste|namaskar|good\s+(morning|afternoon|evening|night)|sup|yo|menu)\W*$/i;

// Returns true when the person's own message was deleted (so it is not remembered).
async function route(d: Deps, upd: any, incoming?: number): Promise<boolean> {
  if (upd.callback_query) { await handleButton(d, upd.callback_query); return false; }
  const msg = upd.message ?? {};
  const chat: number | undefined = msg.chat?.id;
  const raw = String(msg.text ?? "").trim();
  if (chat === undefined || !raw || (msg.chat?.type ?? "private") !== "private") return false; // private chats only
  await d.store.touch(chat);
  if (!raw.startsWith("/")) {
    if ((await d.store.isAwaiting(chat)) || /^https?:\/\//i.test(raw)) await addAndReply(d, chat, raw);
    else if (GREETING.test(raw)) await d.tg.send(chat, ...intro(await view(d, chat)));
    else await d.tg.send(chat, ...menu(await view(d, chat)));
    return false;
  }
  const sp = raw.indexOf(" ");
  const head = sp < 0 ? raw : raw.slice(0, sp);
  const arg = sp < 0 ? "" : raw.slice(sp + 1).trim();
  const cmd = head.split("@")[0].toLowerCase();
  await d.store.setAwaiting(chat, false);
  if (cmd === "/start" || cmd === "/subscribe") {
    await d.store.setOn(chat, true);
    await d.store.log("joined", "alerts on", chat);
    const [t, k] = menu(await view(d, chat));
    await d.tg.send(chat, "✅ <b>You are subscribed.</b>\n⏱ I reply within seconds. You get a message only when something <b>new</b> is published, usually 1 to 2 minutes after it appears.\n\n" + t, k);
  } else if (cmd === "/stop" || cmd === "/unsubscribe") {
    await d.store.setOn(chat, false);
    await d.store.log("stopped", "all alerts off", chat);
    await d.tg.send(chat, STOPPED, STOPPED_KB);
  } else if (cmd === "/menu" || cmd === "/cancel") await d.tg.send(chat, ...menu(await view(d, chat)));
  else if (["/sites", "/status", "/guide", "/help"].includes(cmd)) await d.tg.send(chat, ...screen(cmd.slice(1), await view(d, chat))!);
  else if (cmd === "/watch") {
    const reply = await addPage(d, chat, arg);
    await d.tg.send(chat, reply, reply.startsWith("✅") ? kb([btn("📋 My sites", "mine"), BACK]) : kb([btn("➕ Add a site", "add"), BACK]));
  } else if (cmd === "/unwatch") await d.tg.send(chat, await removePages(d, chat, arg), kb([btn("📋 My sites", "mine"), BACK]));
  else if (cmd === "/clean") {
    const ids = [...(await d.store.takeMessages(chat, true)), ...(incoming !== undefined ? [incoming] : [])];
    await deleteMessages(d, chat, ids);
    await d.tg.send(chat, "🧹 <b>Chat cleaned.</b> Your notice alerts are kept. Everything else I said is removed after 10 minutes anyway, the next time you write to me.", kb([BACK]));
    return true;
  } else await d.tg.send(chat, ...menu(await view(d, chat)));
  return false;
}
