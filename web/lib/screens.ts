import type { Markup } from "./telegram.ts";
import { MAX_USER_SITES } from "./store.ts";

export const esc = (t: unknown) => String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const btn = (text: string, data: string) => ({ text, callback_data: data });
const linkBtn = (text: string, url: string) => ({ text, url });
export const kb = (...rows: Record<string, string>[][]): Markup => ({ inline_keyboard: rows.filter((r) => r.length) });
export const BACK = btn("⬅️ Menu", "menu");
export const short = (t: string, n = 26) => (t.length <= n ? t : t.slice(0, n - 1) + "…");

export type MineSite = { id: string; name: string; url: string; paused?: boolean };
export type CommonSite = { id: string; name: string; url: string; view?: string };
export type View = { on: boolean; mine: MineSite[]; common: CommonSite[]; lastCheck: number | null; now: number };

export const PROFILE = {
  description:
    "Add any website page and get a message here the moment something new is posted there. Ready-made pages for Bihar sports and AFI are included.\n\n" +
    "1. Press START. I reply within seconds.\n2. Use the buttons to see the sites or add your own.\n" +
    "3. Then wait. You get a message only when something NEW is published, usually 1 to 2 minutes after it appears.",
  short_description: "Add a site, get notified when it posts something new. Press Start.",
  commands: [
    { command: "start", description: "Subscribe and open the menu" },
    { command: "menu", description: "Open the menu with buttons" },
    { command: "guide", description: "How to add a page, and which pages to add" },
    { command: "watch", description: "Add a page: /watch <link>" },
    { command: "sites", description: "Your pages and the common pages" },
    { command: "unwatch", description: "Remove one of your pages: /unwatch 1" },
    { command: "status", description: "Is the bot running? Last check time" },
    { command: "clean", description: "Clean this chat (alerts are kept)" },
    { command: "stop", description: "Stop alerts" },
    { command: "help", description: "How this bot works" },
  ],
};

export const HELP =
  "<b>What I do</b>\nI watch web pages and message you here when something new is posted.\n\n" +
  "<b>What to expect (timing)</b>\n• <b>Replies:</b> I answer your commands within seconds.\n• <b>Pages:</b> I check them every minute.\n" +
  "• <b>New notice:</b> you get it usually 1 to 2 minutes after it appears on the website, sometimes up to 10 minutes.\n" +
  "• <b>No messages?</b> That is normal. I only message when something NEW is published. Old notices are not repeated.\n\n" +
  "<b>Commands</b>\n/menu - open the buttons\n/start - subscribe to alerts\n/guide - how to add a page, and which pages to add\n" +
  "/watch &lt;link&gt; - add a page of your own\n/sites - your pages and the common pages\n/unwatch 1 - remove your page number 1\n" +
  "/status - is the bot running, and when it last checked\n/clean - delete the chat messages (your alerts are kept)\n/stop - stop alerts\n/help - show this message\n\n" +
  "🧹 To keep the chat tidy I remove my replies and your commands after 10 minutes, the next time you write to me. Alerts are never removed.\n\n" +
  "🔒 Pages you add are private. Nobody else can see them or get their alerts.";

export const GUIDE =
  "<b>How to add a page</b>\n1. Open the website in your browser and find the page that <b>lists the notices</b>. It is usually called Notice, Circular, Latest News, Recruitment, Registration or Entries.\n" +
  "2. Copy the link from the address bar. Use the list page, not only the home page.\n" +
  "3. Tap <b>➕ Add a site</b> in the menu (/menu) and send me the link. Or send it in one message:\n<code>/watch https://example.gov.in/notices</code>\n" +
  "You can add your own name at the end: <code>/watch https://example.gov.in/notices My district</code>\n" +
  "4. I open the page at once and tell you if it works. After that I message you only when a <b>NEW</b> link appears there (checked every minute).\n\n" +
  `<b>Remove or see your pages</b>\n/sites - your list\n/unwatch 1 - remove number 1\nYou can add up to ${MAX_USER_SITES} pages.\n\n` +
  "<b>Which pages to add</b>\n• The notice, news or results page of your college, university, exam board or office.\n" +
  "• A sports body that runs your event (state or district association, Sports Authority of India, Khelo India).\n• Any public page that shows a list of links.\n" +
  "• Do not add the Bihar sports and AFI pages: I already watch them for everyone (see /sites).\n\n" +
  "<b>If I say it does not work</b>\n• The page must show links in plain view. A login page or a page that only shows pictures cannot be watched.\n" +
  "• Try the notice list page instead of the home page.\n• Only public websites work.\n\n🔒 Your pages are private. Nobody else can see them or get their alerts.";

export const STOPPED = "🔕 <b>Stopped.</b> You will get no more messages. Your own sites are kept, but not checked.\n👉 Tap <b>Turn on alerts</b> any time (I reply within seconds).";
export const STOPPED_KB = kb([btn("🔔 Turn on alerts", "start")]);

export function watchedPageLink(name: string, url: string): string {
  if (!url) return esc(name);
  const link = `<a href="${esc(url)}">${esc(url)}</a>`;
  const hostname = new URL(url).hostname.replace(/^www\./, "");
  return name === hostname ? link : `${esc(name)} · ${link}`;
}

const mineLine = (p: MineSite, i: number) => `${i}. ${watchedPageLink(p.name, p.url)}${p.paused ? " 🔕 stopped" : ""}`;

export function menu(v: View): [string, Markup] {
  if (v.on)
    return [
      "👋 <b>Notice Watch</b>\nI watch web pages for you and message you when something <b>new</b> is posted.\n\n👉 Tap a button below.\n" +
        "⏱ I reply within seconds. New notices reach you usually 1 to 2 minutes after they appear (I check every minute).",
      kb([btn(`📋 My sites (${v.mine.length})`, "mine"), btn(`🌐 Common sites (${v.common.length})`, "common")],
        [btn("➕ Add a site", "add"), btn("📊 Status", "status")], [btn("📖 Guide", "guide"), btn("ℹ️ Help", "help")], [btn("🧹 Clean chat", "clean"), btn("🔕 Stop alerts", "stop")]),
    ];
  return [
    "👋 <b>Notice Watch</b>\nAlerts are <b>off</b>.\n\n👉 Tap <b>Turn on alerts</b> to get a message when a new notice, circular or registration is published.",
    kb([btn("🔔 Turn on alerts", "start")], [btn("🌐 Common sites", "common"), btn("📖 Guide", "guide")]),
  ];
}

export function intro(v: View): [string, Markup] {
  const [text, markup] = menu(v);
  return ["👋 <b>Hello! I am Notice Watch.</b>\nAdd any website page and I message you the moment something new is posted there. You can add up to 5 pages, and the Bihar sports and AFI pages are already included.\n\n" + text.split("\n").slice(1).join("\n"), markup];
}

export function sitesText(v: View): string {
  let t = "<b>Common pages</b> (for everyone, checked every minute)\n" + (v.common.map((s) => `• <a href="${esc(s.url)}">${esc(s.name)}</a>`).join("\n") || "none yet");
  t += "\n\n<b>Your pages</b> (private, only you see them)\n";
  t += v.mine.length ? v.mine.map((p, i) => mineLine(p, i + 1)).join("\n") + "\n\nRemove one with /unwatch 1" : "None yet. Tap ➕ Add a site in /menu.";
  return t;
}

export function mineScreen(v: View, both = false): [string, Markup] {
  const text = both ? sitesText(v)
    : "📋 <b>Your sites</b> (private, only you see them)\n" + (v.mine.length ? v.mine.map((p, i) => mineLine(p, i + 1)).join("\n") : "None yet.\n\n👉 Tap <b>➕ Add a site</b> and send me a link.");
  const rows = v.mine.map((p, i) => [btn(`🗑 Remove ${i + 1}: ${short(p.name)}`, "rm:" + p.id)]);
  rows.push([btn("➕ Add a site", "add"), BACK]);
  return [text, kb(...rows)];
}

export function stopScreen(v: View): [string, Markup] {
  let text = "🔕 <b>Stop alerts</b>\n";
  const rows: Record<string, string>[][] = [];
  if (v.mine.length) {
    text += "👉 Tap a site to <b>stop</b> its alerts. Tap it again to start them again.\n✅ alerts on   🔕 alerts stopped";
    for (const p of v.mine) rows.push([btn((p.paused ? "🔕 " : "✅ ") + short(p.name, 40), "tg:" + p.id)]);
  } else text += "You have no sites of your own yet. You can stop all alerts below.";
  rows.push([btn("🔕 Stop ALL alerts", "stopall")], [BACK]);
  return [text, kb(...rows)];
}

export function commonScreen(v: View): [string, Markup] {
  const rows: Record<string, string>[][] = v.common.map((s) => [linkBtn("🔗 " + short(s.name, 40), s.view || s.url)]);
  rows.push([BACK]);
  return ["🌐 <b>Common sites</b> (for everyone, checked every minute)\n👉 Tap a site to open it.", kb(...rows)];
}

export function addScreen(): [string, Markup] {
  return [
    "➕ <b>Add a site</b>\n\n👉 <b>Send me the link now.</b> Copy it from your browser's address bar.\nUse the page that <b>lists the notices</b>, not only the home page.\n" +
      "Example: <code>https://example.gov.in/notices</code>\nYou can write a name after the link.\n\n⏱ I open it at once and tell you in a few seconds if it works.",
    kb([btn("❌ Cancel", "cancel")]),
  ];
}

export function statusScreen(v: View): [string, Markup] {
  let last: string, alive = false;
  if (v.lastCheck) {
    const mins = Math.max(0, Math.floor((v.now - v.lastCheck) / 60000));
    alive = mins < 3;
    last = mins === 0 ? "just now" : `${mins} minute${mins !== 1 ? "s" : ""} ago`;
  } else last = "not yet";
  return [
    `<b>Bot is running</b> ✅ (replies are instant)\nPage checker: ${alive ? "working ✅" : "may be restarting ⏳"}\nLast check of the pages: ${last}\n` +
      `You: ${v.on ? "subscribed ✅" : "not subscribed (send /start)"}\nCommon pages: ${v.common.length}\nYour own pages: ${v.mine.length}\n\n` +
      "If the last check is more than 10 minutes ago, send /status again after 2 minutes: the checker restarts itself.",
    kb([btn("🔄 Refresh", "status"), BACK]),
  ];
}

export function screen(name: string, v: View): [string, Markup] | null {
  switch (name) {
    case "menu": return menu(v);
    case "mine": return mineScreen(v);
    case "sites": return mineScreen(v, true);
    case "common": return commonScreen(v);
    case "stop": return stopScreen(v);
    case "add": return addScreen();
    case "status": return statusScreen(v);
    case "guide": return [GUIDE, kb([btn("➕ Add a site", "add"), BACK])];
    case "help": return [HELP, kb([BACK])];
  }
  return null;
}
export { btn, kb as keyboard };
