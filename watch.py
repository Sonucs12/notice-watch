#!/usr/bin/env python3
"""Watches web pages and sends a Telegram message when a new notice link appears.

Runs from GitHub Actions (see .github/workflows/watch.yml): a run starts every 5 minutes and stays alive about 4.5 minutes. Standard library only.
People subscribe by sending /start to the bot; the list of pages is in sites.json.
"""
import datetime
import html
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state" / "state.json"
SITES_FILE = ROOT / "sites.json"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 NoticeWatch/1.0"
MAX_PAGE = 3 * 1024 * 1024
MAX_SEEN = 1500          # links remembered per page
MAX_PER_MESSAGE = 10     # notices listed per page per run
SUSPICIOUS = 25          # more new links than this in one run means the page layout changed
FAIL_ALERT = 24          # failed runs in a row before telling people (about 4 hours)


# ---------- reading pages ----------
class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []          # (href, text)
        self._href = None
        self._title = ""
        self._text = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag == "a" and not self._skip:
            d = dict(attrs)
            self._href = d.get("href")
            self._title = d.get("title") or ""
            self._text = []

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self._skip = max(0, self._skip - 1)
        elif tag == "a" and self._href is not None:
            text = " ".join("".join(self._text).split()) or " ".join(self._title.split())
            self.links.append((self._href, text))
            self._href = None

    def handle_data(self, data):
        if self._href is not None and not self._skip:
            self._text.append(data)


def clean_url(base, href):
    href = (href or "").strip()
    if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return None
    url = urllib.parse.urljoin(base, href)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def extract_links(page, base):
    """Returns {absolute_url: title} for the links on a page, in page order."""
    parser = _Links()
    parser.feed(page)
    found = {}
    for href, text in parser.links:
        url = clean_url(base, href)
        if not url or url.rstrip("/") == base.rstrip("/"):
            continue
        is_file = bool(re.search(r"\.(pdf|docx?|xlsx?)($|\?)", url, re.I))
        if len(text) < 4 and not is_file:
            continue
        found.setdefault(url, text or url.rsplit("/", 1)[-1])
    return found


def fetch(url, insecure=False, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json,*/*", "Accept-Language": "en-IN,en;q=0.8,hi;q=0.6"})
    ctx = ssl._create_unverified_context() if insecure else None
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        raw = resp.read(MAX_PAGE + 1)
        if len(raw) > MAX_PAGE:
            raise ValueError("page too large")
        charset = resp.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def read_site(site):
    """Current {url: title} of one watched page."""
    body = fetch(site["url"], insecure=bool(site.get("insecure")))
    if site.get("kind") == "wp-media":
        items = {}
        for row in json.loads(body):
            title = html.unescape(((row.get("title") or {}).get("rendered") or "")).strip()
            if row.get("source_url"):
                items[row["source_url"]] = title or row["source_url"].rsplit("/", 1)[-1]
        return items
    return extract_links(body, site["url"])


# ---------- state ----------
def load_state():
    try:
        data = json.loads(STATE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("offset", 0)
    data.setdefault("chats", [])
    data.setdefault("seen", {})
    data.setdefault("fails", {})
    data.setdefault("day", "")
    return data


def save_state(state):
    saved = {k: v for k, v in state.items() if k != "last_check"}  # in memory only, or every run would make a commit
    text = json.dumps(saved, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not STATE_FILE.exists() or STATE_FILE.read_text("utf-8") != text:
        STATE_FILE.write_text(text, "utf-8")


# ---------- Telegram ----------
class Telegram:
    def __init__(self, token):
        self.base = f"https://api.telegram.org/bot{token}/"

    def call(self, method, **params):
        data = json.dumps(params).encode()
        req = urllib.request.Request(self.base + method, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as err:
            try:
                return json.loads(err.read())
            except ValueError:
                return {"ok": False, "error_code": err.code}

    def send(self, chat, text):
        """Returns False when the person has blocked the bot."""
        for i in range(0, len(text), 3800):
            res = self.call("sendMessage", chat_id=chat, text=text[i:i + 3800], parse_mode="HTML", disable_web_page_preview=True)
            if not res.get("ok") and res.get("error_code") in (400, 403):
                if "blocked" in str(res.get("description", "")) or "chat not found" in str(res.get("description", "")):
                    return False
        return True

    def updates(self, offset, wait=0):
        """wait > 0 holds the request open until a message arrives (long polling)."""
        res = self.call("getUpdates", offset=offset, timeout=wait, allowed_updates=["message"])
        return res.get("result", []) if res.get("ok") else []


PROFILE = {
    "description": (
        "Get an alert here when a new notice, circular or registration appears on the Bihar sports and "
        "Athletics Federation of India websites.\n\n"
        "1. Press START. I reply within seconds (no reply in 5 minutes? press Start again).\n"
        "2. Then wait. You get a message only when something NEW is published, usually 1 to 2 minutes after it appears.\n\n"
        "/status shows that I am running."
    ),
    "short_description": "Alerts for new Bihar sports and athletics notices. Press Start, then wait.",
    "commands": [
        {"command": "start", "description": "Subscribe (I reply in seconds)"},
        {"command": "status", "description": "Is the bot running? Last check time"},
        {"command": "sites", "description": "Pages I am watching"},
        {"command": "stop", "description": "Stop alerts"},
        {"command": "help", "description": "How this bot works"},
    ],
}

HELP = (
    "<b>What I do</b>\n"
    "I watch official sports pages and message you here when a new notice, circular or registration link appears.\n\n"
    "<b>What to expect (timing)</b>\n"
    "• <b>Right now:</b> I reply to your commands within seconds. If I am silent for 5 minutes, send the command again.\n"
    "• <b>Pages:</b> I check them every minute.\n"
    "• <b>New notice:</b> you get it usually 1 to 2 minutes after it appears on the website, sometimes up to 10 minutes.\n"
    "• <b>No messages?</b> That is normal. I only message when something NEW is published. Old notices are not repeated.\n\n"
    "<b>Commands</b>\n"
    "/start - subscribe to alerts\n"
    "/status - is the bot running, and when it last checked\n"
    "/sites - pages I am watching\n"
    "/stop - stop alerts\n"
    "/help - show this message"
)


def ensure_profile(tg, state):
    """Sets the bot intro (shown before Start) and the command menu, only when it changed."""
    stamp = json.dumps(PROFILE, sort_keys=True)
    if state.get("profile") == stamp:
        return
    ok = True
    for method, params in (
        ("setMyDescription", {"description": PROFILE["description"]}),
        ("setMyShortDescription", {"short_description": PROFILE["short_description"]}),
        ("setMyCommands", {"commands": PROFILE["commands"]}),
    ):
        ok = bool(tg.call(method, **params).get("ok")) and ok
    if ok:
        state["profile"] = stamp


def sites_text(sites):
    return "\n".join(f"• <a href=\"{html.escape(s['url'], quote=True)}\">{html.escape(s['name'])}</a>" for s in sites)


def status_text(state, sites, chat):
    when = state.get("last_check")
    if when:
        mins = max(0, int((time.time() - when) // 60))
        last = "just now" if mins == 0 else f"{mins} minute{'s' if mins != 1 else ''} ago"
    else:
        last = "not yet"
    mine = "subscribed ✅" if chat in state["chats"] else "not subscribed (send /start)"
    return (f"<b>Bot is running</b> ✅\nLast check of the pages: {last}\nPages watched: {len(sites)}\n"
            f"Subscribers: {len(state['chats'])}\nYou: {mine}\n\n"
            "If the last check is more than 10 minutes ago, wait a few minutes: the checker restarts itself every 5 minutes.")


def handle_commands(tg, state, sites, wait=0):
    for upd in tg.updates(state["offset"], wait):
        state["offset"] = max(state["offset"], upd["update_id"] + 1)
        msg = upd.get("message") or {}
        chat = (msg.get("chat") or {}).get("id")
        text = (msg.get("text") or "").strip().lower()
        if chat is None or not text.startswith("/"):
            continue
        cmd = text.split()[0].split("@")[0]
        if cmd in ("/start", "/subscribe"):
            if chat not in state["chats"]:
                state["chats"].append(chat)
            tg.send(chat, "✅ <b>You are subscribed.</b>\n\n" + HELP + "\n\n<b>Pages I watch</b>\n" + sites_text(sites))
        elif cmd in ("/stop", "/unsubscribe"):
            state["chats"] = [c for c in state["chats"] if c != chat]
            tg.send(chat, "Stopped. You will get no more messages. Send /start any time to turn alerts on again (I reply within seconds).")
        elif cmd == "/sites":
            tg.send(chat, "<b>Pages I watch</b> (checked every minute)\n" + sites_text(sites))
        elif cmd == "/status":
            tg.send(chat, status_text(state, sites, chat))
        else:
            tg.send(chat, HELP)


# ---------- checking ----------
def check_site(site, state):
    """Returns a list of (url, title) that are new, or None when this was the first look (baseline)."""
    sid = site["id"]
    current = read_site(site)
    if not current:
        raise ValueError("no links found on the page")
    known = state["seen"].get(sid)
    state["fails"][sid] = 0
    merged = (known or []) + [u for u in current if u not in set(known or [])]
    state["seen"][sid] = merged[-MAX_SEEN:]
    if known is None:
        return None
    known_set = set(known)
    return [(u, t) for u, t in current.items() if u not in known_set]


def notice_text(site, new):
    lines = [f"🆕 <b>{html.escape(site['name'])}</b>"]
    for url, title in new[:MAX_PER_MESSAGE]:
        lines.append(f"• <a href=\"{html.escape(url, quote=True)}\">{html.escape(title[:200])}</a>")
    if len(new) > MAX_PER_MESSAGE:
        lines.append(f"…and {len(new) - MAX_PER_MESSAGE} more on the page")
    return "\n".join(lines)


def check_all(tg, state, sites, today):
    """Looks at every page once and tells the subscribers about new links. Returns the number of messages."""
    outbox = []
    for site in sites:
        sid = site["id"]
        try:
            new = check_site(site, state)
        except Exception as err:  # one broken page must not stop the others
            state["fails"][sid] = state["fails"].get(sid, 0) + 1
            print(f"[{sid}] failed: {err}", file=sys.stderr)
            if state["fails"][sid] == FAIL_ALERT:
                outbox.append(f"⚠️ I cannot read <b>{html.escape(site['name'])}</b> for a long time. The site may be down or may have blocked me.")
            continue
        if new is None:
            print(f"[{sid}] first look, remembered the current links")
        elif len(new) > SUSPICIOUS:
            print(f"[{sid}] {len(new)} new links at once, treated as a layout change")
            outbox.append(f"ℹ️ <b>{html.escape(site['name'])}</b> changed its page layout, so I cannot tell what is new. Please open it once: {html.escape(site['url'])}")
        elif new:
            print(f"[{sid}] {len(new)} new")
            outbox.append(notice_text(site, new))
    for text in outbox:
        for chat in list(state["chats"]):
            if not tg.send(chat, text):
                state["chats"].remove(chat)
    state["last_check"] = time.time()
    state["day"] = today  # one small commit a day keeps the schedule from being paused for inactivity
    return len(outbox)


def run(tg, state, sites, today):
    """One pass: answer waiting messages, then check the pages."""
    ensure_profile(tg, state)
    handle_commands(tg, state, sites)
    return check_all(tg, state, sites, today)


def serve(tg, state, sites, seconds, check_every, today, save, clock=time.monotonic):
    """Stays alive for `seconds`: replies to Telegram within a second or two and checks the pages every `check_every` seconds."""
    end = clock() + seconds
    next_check = clock()
    ensure_profile(tg, state)
    sent = 0
    while True:
        remaining = end - clock()
        if remaining <= 0:
            break
        if clock() >= next_check and remaining > 5:
            sent += check_all(tg, state, sites, today())
            next_check = clock() + check_every
        handle_commands(tg, state, sites, wait=int(min(20, max(0, end - clock() - 1))))
        save(state)
    return sent


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("TELEGRAM_BOT_TOKEN is not set")
    sites = json.loads(SITES_FILE.read_text("utf-8"))
    state = load_state()
    live = int(os.environ.get("LIVE_SECONDS", "0") or 0)
    if live > 0:
        count = serve(Telegram(token), state, sites, live, int(os.environ.get("CHECK_EVERY", "60")),
                      lambda: datetime.date.today().isoformat(), lambda st: save_state(st))
    else:
        count = run(Telegram(token), state, sites, datetime.date.today().isoformat())
    save_state(state)
    print(f"done, {count} message(s), {len(state['chats'])} subscriber(s)")


if __name__ == "__main__":
    main()
