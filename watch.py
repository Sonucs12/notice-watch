#!/usr/bin/env python3
"""Watches web pages and sends a Telegram message when a new notice link appears.

Runs from GitHub Actions (see .github/workflows/watch.yml): each run stays alive about 5 minutes and queues the next one. Standard library only.
People subscribe by sending /start to the bot. The common pages are in sites.json; every person can also add pages of their own
with /watch <link>, and only that person sees them and gets their alerts.
"""
import concurrent.futures
import datetime
import hashlib
import html
import ipaddress
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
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
FAIL_ALERT = 360         # failed checks in a row before telling people (checks run every minute: about 6 hours), told once per streak
MAX_USER_SITES = 5       # pages one person can add
MAX_USER_PAGES = 40      # added pages in total (keeps every check fast)
USER_TIMEOUT = 15        # seconds to wait for a page somebody added
WORKERS = 8              # pages read at the same time
MAX_RENDERED = 6         # pages that need the browser (JavaScript pages), in total
RENDER_TIMEOUT = 25      # seconds to wait for a JavaScript page to load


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
        if re.search(r"\.(jpe?g|png|gif|webp|svg|ico|bmp|mp4|mp3)($|\?)", url, re.I):
            continue                      # pictures and media are page decoration, not notices
        is_file = bool(re.search(r"\.(pdf|docx?|xlsx?)($|\?)", url, re.I))
        if len(text) < 4 and not is_file:
            continue
        found.setdefault(url, text or url.rsplit("/", 1)[-1])
    return found


def check_public(url):
    """Raises ValueError unless the link points to a public website (blocks local and internal addresses)."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError("that is not a web link")
    if parts.username or parts.password:
        raise ValueError("the link must not contain a login")
    if parts.port not in (None, 80, 443):
        raise ValueError("only normal web links are allowed")
    try:
        infos = socket.getaddrinfo(host, parts.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ValueError("that website name was not found")
    for info in infos:
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise ValueError("that is not a public website")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, insecure=False, timeout=30, safe=False):
    """safe=True is used for pages people added: every address (also after a redirect) must be a public website."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json,*/*", "Accept-Language": "en-IN,en;q=0.8,hi;q=0.6"})
    ctx = ssl._create_unverified_context() if insecure else None
    if safe:
        check_public(url)
        opener = urllib.request.build_opener(_SafeRedirect)
    else:
        opener = urllib.request.build_opener()
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(MAX_PAGE + 1)
        if len(raw) > MAX_PAGE:
            raise ValueError("page too large")
        charset = resp.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def explain_empty(site, body, where):
    """Log only: why no links were found (a blocked page, a login page, links without a real address...)."""
    title = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    text = " ".join(re.sub(r"(?is)<(script|style|noscript).*?</\1>|<[^>]+>", " ", body).split())
    print(f"[{site['id']}] no usable links {where}: {len(body)} bytes, "
          f"{len(re.findall(r'<a[\s>]', body, re.I))} <a> tags, {len(re.findall(r'<button', body, re.I))} buttons, "
          f"title={html.unescape(title.group(1).strip())[:80] if title else None!r}, text starts: {text[:300]!r}", file=sys.stderr)
    if _render_notes.get(site["url"]):
        print(f"[{site['id']}] browser notes: {_render_notes[site['url']]}", file=sys.stderr)


def read_site(site):
    """Current {url: title} of one watched page."""
    user = bool(site.get("user"))
    if site["id"] in _render_ids or site.get("js"):   # known to need JavaScript: go straight to the browser
        shown = render_page(site["url"], safe=user)
        found = extract_links(shown, site["url"])
        if not found:
            explain_empty(site, shown, "after the browser ran its JavaScript")
        return found
    body = fetch(site["url"], insecure=bool(site.get("insecure")) and not user, timeout=USER_TIMEOUT if user else 30, safe=user)
    if site.get("kind") == "wp-media":
        items = {}
        for row in json.loads(body):
            title = html.unescape(((row.get("title") or {}).get("rendered") or "")).strip()
            if row.get("source_url"):
                items[row["source_url"]] = title or row["source_url"].rsplit("/", 1)[-1]
        return items
    found = extract_links(body, site["url"])
    if not found and looks_like_js_page(body):
        # The page builds its links with JavaScript: open it in a real (hidden) browser, and remember to do so for this page.
        if site["id"] not in _render_ids and len(_render_ids) >= MAX_RENDERED:
            raise ValueError("too many JavaScript pages are watched already")
        _render_ids.add(site["id"])
        found = extract_links(render_page(site["url"], safe=user), site["url"])
    if not found:
        explain_empty(site, body, "in the plain page")
    return found


# ---------- JavaScript pages (hidden browser) ----------
class BrowserPending(Exception):
    """The browser is still being prepared: try again at the next check (not a failure of the page)."""


_render_ids = set()               # pages found to need JavaScript
_render_notes = {}                # url -> what went wrong while the browser loaded it (for the log)
_browser_state = {"state": "none"}   # none, installing, ready, failed
_browser_lock = threading.Lock()
_render_lock = threading.Lock()   # one page at a time in the browser


def looks_like_js_page(body):
    """A page without links that is an empty shell for a JavaScript app."""
    text = " ".join(re.sub(r"(?is)<(script|style|noscript).*?</\1>|<[^>]+>", " ", body).split())
    return bool(re.search(r"enable javascript|javascript is (required|disabled)|<noscript|id=[\"'](root|app|__next|__nuxt)[\"']|<app-root", body, re.I)) or (
        len(text) < 400 and bool(re.search(r"<script", body, re.I)))


def _install_browser():
    try:
        try:
            import playwright  # noqa: F401
        except ImportError:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "playwright"], check=True, timeout=300)
        if not os.environ.get("CHROME_PATH"):
            subprocess.run([sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"], check=True, timeout=600)
        _browser_state["state"] = "ready"
        print("browser ready")
    except Exception as err:
        _browser_state["state"] = "failed"
        print(f"browser install failed: {err}", file=sys.stderr)


def start_browser_install():
    """Prepares the browser in the background, so Telegram replies never wait for it."""
    with _browser_lock:
        if _browser_state["state"] != "none":
            return
        _browser_state["state"] = "installing"
    threading.Thread(target=_install_browser, daemon=True).start()


def render_page(url, safe=False):
    """HTML of a page after its JavaScript ran. safe=True: only public websites may be loaded (pages people added)."""
    state = _browser_state["state"]
    if state == "none":
        start_browser_install()
        state = "installing"
    if state == "installing":
        raise BrowserPending("the browser is still being prepared")
    if state == "failed":
        raise RuntimeError("the browser could not be installed")
    from playwright.sync_api import sync_playwright
    hosts = {}

    def guard(route):
        req = route.request
        if req.resource_type in ("image", "media", "font"):
            return route.abort()
        scheme = req.url.split(":", 1)[0].lower()
        if scheme in ("data", "blob", "about"):
            return route.continue_()
        if safe:
            host = urllib.parse.urlsplit(req.url).hostname or ""
            if host not in hosts:
                try:
                    check_public(req.url)
                    hosts[host] = True
                except ValueError:
                    hosts[host] = False
            if not hosts[host] or scheme not in ("http", "https"):
                return route.abort()
        return route.continue_()

    with _render_lock, sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"], executable_path=os.environ.get("CHROME_PATH") or None)
        try:
            context = browser.new_context(user_agent=UA, locale="en-IN", accept_downloads=False)
            context.route("**/*", guard)
            page = context.new_page()
            page.set_default_timeout(RENDER_TIMEOUT * 1000)
            notes = _render_notes[url] = []

            def note(text):
                if len(notes) < 12:
                    notes.append(text[:200])
            page.on("pageerror", lambda err: note(f"page error: {err}"))
            page.on("console", lambda m: note(f"console {m.type}: {m.text}") if m.type in ("error", "warning") else None)
            page.on("requestfailed", lambda r: note(f"request failed: {r.url} {r.failure}"))
            page.on("response", lambda r: note(f"HTTP {r.status}: {r.url}") if r.status >= 400 else None)
            try:
                page.goto(url, wait_until="networkidle")
            except Exception as err:      # a page that never gets quiet: use what it has shown so far
                print(f"render {url}: {err}", file=sys.stderr)
            try:   # a loading screen can stay up after the network is quiet: wait until the page shows links
                page.wait_for_selector("a[href]", state="attached", timeout=RENDER_TIMEOUT * 1000)
            except Exception:
                pass
            page.wait_for_timeout(1500)
            try:   # for the log: what the person would see
                notes.append("visible text: " + " ".join(page.inner_text("body").split())[:500])
                notes.append("root html: " + " ".join((page.inner_html("#root") if page.query_selector("#root") else "(no #root)").split())[:500])
                notes.append("elements: " + str(page.evaluate("document.querySelectorAll('*').length")))
            except Exception as err:
                notes.append(f"could not read the page: {err}")
            return page.content()
        finally:
            browser.close()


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
    data.setdefault("user_sites", {})   # {chat id: [{"id", "name", "url"}]}, private to that chat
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
        except (OSError, ValueError) as err:  # network problem: wait a little and let the caller try again
            print(f"telegram {method} failed: {err}", file=sys.stderr)
            time.sleep(3)
            return {"ok": False, "error_code": 0}

    def send(self, chat, text, markup=None):
        """Returns False when the person has blocked the bot. markup: buttons under the (last part of the) message."""
        for i in range(0, len(text), 3800):
            extra = {"reply_markup": markup} if markup and i + 3800 >= len(text) else {}
            res = self.call("sendMessage", chat_id=chat, text=text[i:i + 3800], parse_mode="HTML", disable_web_page_preview=True, **extra)
            if not res.get("ok") and res.get("error_code") in (400, 403):
                if "blocked" in str(res.get("description", "")) or "chat not found" in str(res.get("description", "")):
                    return False
        return True

    def edit(self, chat, message_id, text, markup=None):
        """Changes a message in place (used when a button is tapped). True when the message now shows this text."""
        extra = {"reply_markup": markup} if markup else {}
        res = self.call("editMessageText", chat_id=chat, message_id=message_id, text=text[:3800], parse_mode="HTML",
                        disable_web_page_preview=True, **extra)
        return bool(res.get("ok")) or "not modified" in str(res.get("description", ""))

    def answer(self, callback_id, text=""):
        """Stops the spinner on a tapped button."""
        self.call("answerCallbackQuery", callback_query_id=callback_id, text=text[:150])

    def updates(self, offset, wait=0):
        """wait > 0 holds the request open until a message arrives (long polling)."""
        res = self.call("getUpdates", offset=offset, timeout=wait, allowed_updates=["message", "callback_query"])
        return res.get("result", []) if res.get("ok") else []


PROFILE = {
    "description": (
        "Get an alert here when a new notice, circular or registration appears on the Bihar sports and "
        "Athletics Federation of India websites. You can also add your own pages.\n\n"
        "1. Press START. I reply within seconds (no reply in 5 minutes? press Start again).\n"
        "2. Use the buttons to see the sites or add your own.\n"
        "3. Then wait. You get a message only when something NEW is published, usually 1 to 2 minutes after it appears."
    ),
    "short_description": "Alerts for new Bihar sports and athletics notices. Press Start, then wait.",
    "commands": [
        {"command": "start", "description": "Subscribe and open the menu (I reply in seconds)"},
        {"command": "menu", "description": "Open the menu with buttons"},
        {"command": "guide", "description": "How to add a page, and which pages to add"},
        {"command": "watch", "description": "Add a page: /watch <link>"},
        {"command": "sites", "description": "Your pages and the common pages"},
        {"command": "unwatch", "description": "Remove one of your pages: /unwatch 1"},
        {"command": "status", "description": "Is the bot running? Last check time"},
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
    "/menu - open the buttons\n"
    "/start - subscribe to alerts\n"
    "/guide - how to add a page, and which pages to add\n"
    "/watch &lt;link&gt; - add a page of your own\n"
    "/sites - your pages and the common pages\n"
    "/unwatch 1 - remove your page number 1\n"
    "/status - is the bot running, and when it last checked\n"
    "/stop - stop alerts\n"
    "/help - show this message\n\n"
    "🔒 Pages you add are private. Nobody else can see them or get their alerts."
)

GUIDE = (
    "<b>How to add a page</b>\n"
    "1. Open the website in your browser and find the page that <b>lists the notices</b>. It is usually called Notice, Circular, Latest News, Recruitment, Registration or Entries.\n"
    "2. Copy the link from the address bar. Use the list page, not only the home page.\n"
    "3. Tap <b>➕ Add a site</b> in the menu (/menu) and send me the link. Or send it in one message:\n"
    "<code>/watch https://example.gov.in/notices</code>\n"
    "You can add your own name at the end: <code>/watch https://example.gov.in/notices My district</code>\n"
    "4. I open the page at once and tell you if it works. After that I message you only when a <b>NEW</b> link appears there (checked every minute).\n\n"
    "<b>Remove or see your pages</b>\n"
    "/sites - your list\n"
    "/unwatch 1 - remove number 1\n"
    "You can add up to 5 pages.\n\n"
    "<b>Which pages to add</b>\n"
    "• The Notice or Circular page of the association that runs your event (state or district athletics association, school sports board).\n"
    "• Sports Authority of India: sportsauthorityofindia.nic.in\n"
    "• Khelo India: kheloindia.gov.in\n"
    "• Your college, university or exam board notice page.\n"
    "• Do not add the Bihar and Athletics Federation pages: I already watch them for everyone (see /sites).\n\n"
    "<b>If I say it does not work</b>\n"
    "• The page must show links in plain view. A login page or a page that only shows pictures cannot be watched.\n"
    "• Try the notice list page instead of the home page.\n"
    "• Only public websites work.\n\n"
    "🔒 Your pages are private. Nobody else can see them or get their alerts."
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


def esc(text):
    return html.escape(str(text), quote=True)


def sites_text(sites):
    return "\n".join(f"• <a href=\"{esc(s['url'])}\">{esc(s['name'])}</a>" for s in sites)


def my_sites(state, chat):
    return state.setdefault("user_sites", {}).get(str(chat), [])


def sites_reply(state, sites, chat):
    """The common pages, then the pages of this person only."""
    text = "<b>Common pages</b> (for everyone, checked every minute)\n" + sites_text(sites)
    mine = my_sites(state, chat)
    text += "\n\n<b>Your pages</b> (private, only you see them)\n"
    if mine:
        text += "\n".join(f"{i}. <a href=\"{esc(p['url'])}\">{esc(p['name'])}</a>" + (" 🔕 stopped" if p.get("paused") else "") for i, p in enumerate(mine, 1))
        text += "\n\nRemove one with /unwatch 1"
    else:
        text += "None yet. Tap ➕ Add a site in /menu."
    return text


def status_text(state, sites, chat):
    when = state.get("last_check")
    if when:
        mins = max(0, int((time.time() - when) // 60))
        last = "just now" if mins == 0 else f"{mins} minute{'s' if mins != 1 else ''} ago"
    else:
        last = "checking now"
    mine = "subscribed ✅" if chat in state["chats"] else "not subscribed (send /start)"
    return (f"<b>Bot is running</b> ✅\nLast check of the pages: {last}\nYou: {mine}\n"
            f"Common pages: {len(sites)}\nYour own pages: {len(my_sites(state, chat))}\n\n"
            "If the last check is more than 10 minutes ago, send /status again after 2 minutes: the checker restarts itself.")


# ---------- pages added by people ----------
def normalize_url(raw):
    raw = raw.strip().strip("<>")
    if not raw or re.search(r"\s", raw):
        raise ValueError("send one link")
    if len(raw) > 300:
        raise ValueError("that link is too long")
    if "://" not in raw:
        raw = "https://" + raw
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname or "." not in parts.hostname:
        raise ValueError("that does not look like a website link")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def site_id(url):
    return "u" + hashlib.sha1(url.encode()).hexdigest()[:10]


def why(err):
    if isinstance(err, urllib.error.HTTPError):
        return f"the website answered with error {err.code}"
    if isinstance(err, (urllib.error.URLError, OSError)):
        return "the website did not answer"
    if isinstance(err, ValueError):
        return str(err)
    return "something went wrong"


def add_page(state, sites, chat, arg):
    """Adds a page for one person. Returns the reply text."""
    if chat not in state["chats"]:
        return "Send /start first, then add your page."
    if not arg.strip():
        return "Send the link after the command, like this:\n<code>/watch https://example.gov.in/notices</code>\n\nSend /guide for the full steps."
    link, _, label = arg.strip().partition(" ")
    try:
        url = normalize_url(link)
    except ValueError as err:
        return f"❌ {esc(err)}. Example:\n<code>/watch https://example.gov.in/notices</code>"
    sid = site_id(url)
    mine = my_sites(state, chat)
    if any(p["id"] == sid for p in mine):
        return "You already watch this page. Send /sites to see your list."
    if any(s["url"].rstrip("/").lower() == url.rstrip("/").lower() for s in sites):
        return "I already watch this page for everyone, so you will get its alerts. Send /sites to see the list."
    if len(mine) >= MAX_USER_SITES:
        return f"You can add up to {MAX_USER_SITES} pages. Remove one first with /unwatch 1 (see /sites)."
    taken = {p["id"] for items in state["user_sites"].values() for p in items}
    if sid not in taken and len(taken) >= MAX_USER_PAGES:
        return "The bot has too many added pages right now, so I cannot add more. Please try again later."
    name = " ".join("".join(ch for ch in label if ch.isprintable()).split())[:40] or (urllib.parse.urlsplit(url).hostname or url).removeprefix("www.")
    page = {"id": sid, "name": name, "url": url, "user": True}
    try:
        current = read_site(page)
    except BrowserPending:
        return "⏳ This page needs my browser, and it is still starting. Send the same /watch again in 2 minutes."
    except Exception as err:
        return (f"❌ I could not open that page: {esc(why(err))}.\nCheck the link, or try the notice list page. Send /guide for help.")
    if not current:
        return ("❌ I opened the page but found no links on it. It may need a login or load its list in a way I cannot read. "
                "Try the notice list page. Send /guide for help.")
    state["user_sites"].setdefault(str(chat), []).append({"id": sid, "name": name, "url": url})
    state["seen"].setdefault(sid, list(current)[-MAX_SEEN:])
    state["fails"][sid] = 0
    return (f"✅ <b>Added:</b> {esc(name)}\nI found {len(current)} links there now and remembered them. "
            "From now on I message you only when a <b>NEW</b> link appears (checked every minute, usually 1 to 2 minutes after it is published).\n"
            "Only you can see this page. Send /sites to see your list.")


def remove_page(state, chat, arg):
    mine = my_sites(state, chat)
    arg = arg.strip().lower()
    if not mine:
        return "You have no pages of your own. Send /guide to see how to add one."
    if arg == "all":
        gone = list(mine)
    elif arg.isdigit() and 1 <= int(arg) <= len(mine):
        gone = [mine[int(arg) - 1]]
    else:
        return "Send the number of the page, like <code>/unwatch 1</code>. Send /sites to see the numbers."
    state["user_sites"][str(chat)] = [p for p in mine if p not in gone]
    if not state["user_sites"][str(chat)]:
        del state["user_sites"][str(chat)]
    still = {p["id"] for items in state["user_sites"].values() for p in items}
    for p in gone:
        if p["id"] not in still:       # nobody else watches it: forget it
            state["seen"].pop(p["id"], None)
            state["fails"].pop(p["id"], None)
    return "Removed: " + ", ".join(esc(p["name"]) for p in gone)


# ---------- buttons ----------
AWAIT_SECONDS = 600     # how long the bot waits for a link after "Add a site"


def btn(text, data):
    return {"text": text, "callback_data": data}


def link_btn(text, url):
    return {"text": text, "url": url}


def keyboard(*rows):
    return {"inline_keyboard": [list(r) for r in rows if r]}


BACK = btn("⬅️ Menu", "menu")


def short(text, n=26):
    text = str(text)
    return text if len(text) <= n else text[:n - 1] + "…"


def menu_screen(state, sites, chat):
    mine = my_sites(state, chat)
    if chat in state["chats"]:
        text = ("👋 <b>Notice Watch</b>\nI watch sports and athletics pages and message you when something <b>new</b> is published.\n\n"
                "👉 Tap a button below.\n"
                "⏱ I reply within seconds. New notices reach you usually 1 to 2 minutes after they appear (I check every minute).")
        markup = keyboard(
            [btn(f"📋 My sites ({len(mine)})", "mine"), btn(f"🌐 Common sites ({len(sites)})", "common")],
            [btn("➕ Add a site", "add"), btn("📊 Status", "status")],
            [btn("📖 Guide", "guide"), btn("ℹ️ Help", "help")],
            [btn("🔕 Stop alerts", "stop")])
    else:
        text = ("👋 <b>Notice Watch</b>\nAlerts are <b>off</b>.\n\n👉 Tap <b>Turn on alerts</b> to get a message when a new notice, circular or registration is published.")
        markup = keyboard([btn("🔔 Turn on alerts", "start")], [btn("🌐 Common sites", "common"), btn("📖 Guide", "guide")])
    return text, markup


def mine_screen(state, sites, chat, both=False):
    """Your private pages (and, for /sites, the common pages too), with a remove button for each of yours."""
    mine = my_sites(state, chat)
    if both:
        text = sites_reply(state, sites, chat)
    else:
        text = "📋 <b>Your sites</b> (private, only you see them)\n"
        text += ("\n".join(f"{i}. <a href=\"{esc(p['url'])}\">{esc(p['name'])}</a>" + (" 🔕 stopped" if p.get("paused") else "") for i, p in enumerate(mine, 1))
                 if mine else "None yet.\n\n👉 Tap <b>➕ Add a site</b> and send me a link.")
    rows = [[btn(f"🗑 Remove {i}: {short(p['name'])}", "rm:" + p["id"])] for i, p in enumerate(mine, 1)]
    rows.append([btn("➕ Add a site", "add"), BACK])
    return text, keyboard(*rows)


def stop_screen(state, chat):
    """Choose which of your own sites to stop (or start again), or stop everything."""
    mine = my_sites(state, chat)
    text = "🔕 <b>Stop alerts</b>\n"
    rows = []
    if mine:
        text += "👉 Tap a site to <b>stop</b> its alerts. Tap it again to start them again.\n✅ alerts on   🔕 alerts stopped"
        for p in mine:
            rows.append([btn(("🔕 " if p.get("paused") else "✅ ") + short(p["name"], 40), "tg:" + p["id"])])
    else:
        text += "You have no sites of your own yet. You can stop all alerts below."
    rows.append([btn("🔕 Stop ALL alerts", "stopall")])
    rows.append([BACK])
    return text, keyboard(*rows)


def common_screen(sites):
    text = "🌐 <b>Common sites</b> (for everyone, checked every minute)\n👉 Tap a site to open it."
    rows = [[link_btn("🔗 " + short(s["name"], 40), s.get("view") or s["url"])] for s in sites]
    rows.append([BACK])
    return text, keyboard(*rows)


def add_screen():
    text = ("➕ <b>Add a site</b>\n\n👉 <b>Send me the link now.</b> Copy it from your browser's address bar.\n"
            "Use the page that <b>lists the notices</b>, not only the home page.\n"
            "Example: <code>https://example.gov.in/notices</code>\n"
            "You can write a name after the link.\n\n"
            "⏱ I open it at once and tell you in a few seconds if it works.")
    return text, keyboard([btn("❌ Cancel", "cancel")])


def screen(name, state, sites, chat):
    """(text, buttons) for a button or command, or None for an unknown one."""
    if name == "menu":
        return menu_screen(state, sites, chat)
    if name == "mine":
        return mine_screen(state, sites, chat)
    if name == "sites":
        return mine_screen(state, sites, chat, both=True)
    if name == "common":
        return common_screen(sites)
    if name == "stop":
        return stop_screen(state, chat)
    if name == "add":
        return add_screen()
    if name == "status":
        return status_text(state, sites, chat), keyboard([btn("🔄 Refresh", "status"), BACK])
    if name == "guide":
        return GUIDE, keyboard([btn("➕ Add a site", "add"), BACK])
    if name == "help":
        return HELP, keyboard([BACK])


def subscribe(state, chat):
    if chat not in state["chats"]:
        state["chats"].append(chat)


def unsubscribe(state, chat):
    state["chats"] = [c for c in state["chats"] if c != chat]
    state.setdefault("awaiting", {}).pop(str(chat), None)


STOPPED = ("🔕 <b>Stopped.</b> You will get no more messages. Your own sites are kept, but not checked.\n"
           "👉 Tap <b>Turn on alerts</b> any time (I reply within seconds).")


def is_waiting(state, chat):
    waiting = state.setdefault("awaiting", {})
    since = waiting.get(str(chat))
    if since is not None and time.time() - since > AWAIT_SECONDS:
        waiting.pop(str(chat), None)
        return False
    return since is not None


def add_and_reply(tg, state, sites, chat, text):
    """The person sent a link: add it, say what happened, and offer the next step."""
    reply = add_page(state, sites, chat, text)
    if reply.startswith("✅"):
        state.setdefault("awaiting", {}).pop(str(chat), None)
        tg.send(chat, reply, keyboard([btn("➕ Add another", "add"), btn("📋 My sites", "mine")], [BACK]))
    elif is_waiting(state, chat):
        tg.send(chat, reply + "\n\n👉 Send another link to try again, or tap Cancel.", keyboard([btn("❌ Cancel", "cancel")]))
    else:
        tg.send(chat, reply, keyboard([btn("➕ Add a site", "add"), BACK]))


def handle_button(tg, state, sites, query):
    message = query.get("message") or {}
    chat_info = message.get("chat") or {}
    chat, mid, data = chat_info.get("id"), message.get("message_id"), str(query.get("data") or "")
    tg.answer(query.get("id"))
    if chat is None or mid is None or chat_info.get("type", "private") != "private":
        return

    def show(name):
        shown = screen(name, state, sites, chat)
        if shown and not tg.edit(chat, mid, *shown):
            tg.send(chat, *shown)

    waiting = state.setdefault("awaiting", {})
    if data in ("start", "stop", "stopall", "menu", "mine", "common", "status", "guide", "help", "cancel") or data.startswith("tg:"):
        waiting.pop(str(chat), None)
    if data == "start":
        subscribe(state, chat)
        show("menu")
    elif data == "stop":
        show("stop")
    elif data.startswith("tg:"):
        for p in my_sites(state, chat):
            if p["id"] == data[3:]:
                if p.get("paused"):
                    p.pop("paused")
                else:
                    p["paused"] = True
        show("stop")
    elif data == "stopall":
        unsubscribe(state, chat)
        if not tg.edit(chat, mid, STOPPED, keyboard([btn("🔔 Turn on alerts", "start")])):
            tg.send(chat, STOPPED, keyboard([btn("🔔 Turn on alerts", "start")]))
    elif data == "cancel":
        show("menu")
    elif data == "add":
        if chat not in state["chats"]:
            tg.send(chat, "👉 First turn on alerts, then add your site.", keyboard([btn("🔔 Turn on alerts", "start")]))
            return
        waiting[str(chat)] = time.time()
        tg.send(chat, *add_screen())           # a new message, so the person can answer right under it
    elif data.startswith("rm:"):
        ids = [p["id"] for p in my_sites(state, chat)]
        if data[3:] in ids:
            remove_page(state, chat, str(ids.index(data[3:]) + 1))
        show("mine")
    else:
        show(data)


def handle_commands(tg, state, sites, wait=0):
    for upd in tg.updates(state["offset"], wait):
        state["offset"] = max(state["offset"], upd["update_id"] + 1)
        try:
            handle_update(tg, state, sites, upd)
        except Exception as err:   # one bad message must never stop the bot (it is already marked as read)
            print(f"update {upd.get('update_id')} failed: {type(err).__name__}: {err}", file=sys.stderr)


def handle_update(tg, state, sites, upd):
    if upd.get("callback_query"):
        handle_button(tg, state, sites, upd["callback_query"])
        return
    msg = upd.get("message") or {}
    chat_info = msg.get("chat") or {}
    chat = chat_info.get("id")
    raw = (msg.get("text") or "").strip()
    if chat is None or not raw or chat_info.get("type", "private") != "private":
        return                       # only private chats, so nobody else can see a person's pages
    if not raw.startswith("/"):
        if is_waiting(state, chat) or re.match(r"https?://", raw, re.I):
            add_and_reply(tg, state, sites, chat, raw)       # the link after "Add a site" (or a link sent on its own)
        else:
            tg.send(chat, *menu_screen(state, sites, chat))
        return
    head, _, arg = raw.partition(" ")
    cmd = head.split("@")[0].lower()
    arg = arg.strip()
    state.setdefault("awaiting", {}).pop(str(chat), None)
    if cmd in ("/start", "/subscribe"):
        subscribe(state, chat)
        tg.send(chat, "✅ <b>You are subscribed.</b>\n⏱ I reply within seconds. You get a message only when something <b>new</b> is published, usually 1 to 2 minutes after it appears.\n\n" + menu_screen(state, sites, chat)[0],
                menu_screen(state, sites, chat)[1])
    elif cmd in ("/stop", "/unsubscribe"):
        unsubscribe(state, chat)
        tg.send(chat, STOPPED, keyboard([btn("🔔 Turn on alerts", "start")]))
    elif cmd in ("/menu", "/cancel"):
        tg.send(chat, *menu_screen(state, sites, chat))
    elif cmd in ("/sites", "/status", "/guide", "/help"):
        tg.send(chat, *screen(cmd[1:], state, sites, chat))
    elif cmd == "/watch":
        reply = add_page(state, sites, chat, arg)
        tg.send(chat, reply, keyboard([btn("📋 My sites", "mine"), BACK]) if reply.startswith("✅") else keyboard([btn("➕ Add a site", "add"), BACK]))
    elif cmd == "/unwatch":
        tg.send(chat, remove_page(state, chat, arg), keyboard([btn("📋 My sites", "mine"), BACK]))
    else:
        tg.send(chat, *menu_screen(state, sites, chat))


# ---------- checking ----------
def check_site(site, state, current=None):
    """Returns a list of (url, title) that are new, or None when this was the first look (baseline)."""
    sid = site["id"]
    if current is None:
        current = read_site(site)
    if not current:
        raise ValueError("no links found on the page (see the log line above for why)")
    known = state["seen"].get(sid)
    state["fails"][sid] = 0
    merged = (known or []) + [u for u in current if u not in set(known or [])]
    state["seen"][sid] = merged[-MAX_SEEN:]
    if known is None:
        return None
    known_set = set(known)
    return [(u, t) for u, t in current.items() if u not in known_set]


def page_label(url):
    parts = urllib.parse.urlsplit(url)
    label = (parts.hostname or url).removeprefix("www.") + (parts.path.rstrip("/") if parts.path != "/" else "")
    return label if len(label) <= 55 else label[:52] + "..."


def notice_text(site, new):
    """Site name, a gap, what was published (each notice after a pointing hand), then the page it was found on."""
    page = site.get("view") or site["url"]
    count = min(len(new), MAX_PER_MESSAGE)
    lines = [f"🆕 <b>{html.escape(site['name'])}</b>", "",
             "📢 <b>New notice published</b>" if len(new) == 1 else "📢 <b>New notices published</b>", ""]
    for url, title in new[:MAX_PER_MESSAGE]:
        lines.append(f"👉 <a href=\"{html.escape(url, quote=True)}\">{html.escape(title[:200])}</a>")
    if len(new) > count:
        lines.append(f"…and {len(new) - count} more on the page")
    lines += ["", f"📍 Found on page: <a href=\"{html.escape(page, quote=True)}\">{html.escape(page_label(page))}</a>"]
    return "\n".join(lines)


def watch_list(state, sites):
    """Every page to check, with who gets its alerts: {"id", "name", "url", "to": {chat: name shown to that chat}}.
    Common pages go to every subscriber. A page somebody added goes only to the people who added it (under their own name for it)."""
    pages = [dict(s, to={c: s["name"] for c in state["chats"]}) for s in sites]
    added = {}
    for chat, items in state.get("user_sites", {}).items():
        if int(chat) not in state["chats"]:
            continue                      # not subscribed: nothing is checked or sent for them
        for item in items:
            if item.get("paused"):
                continue                  # the person stopped alerts for this site
            page = added.setdefault(item["id"], {"id": item["id"], "name": item["name"], "url": item["url"], "user": True, "to": {}})
            page["to"][int(chat)] = item["name"]
    return pages + list(added.values())[:MAX_USER_PAGES]


def read_all(pages):
    """Reads the pages a few at a time. Returns {id: (links, error)}."""
    def one(page):
        try:
            return page["id"], read_site(page), None
        except Exception as err:
            return page["id"], None, err
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return {sid: (cur, err) for sid, cur, err in pool.map(one, pages)}


def check_all(tg, state, sites, today):
    """Looks at every page once and tells the right people about new links. Returns the number of messages."""
    outbox = []                       # (chat, text)
    pages = watch_list(state, sites)
    results = read_all(pages)
    for page in pages:
        sid = page["id"]
        current, err = results[sid]
        try:
            if err:
                raise err
            new = check_site(page, state, current)
        except BrowserPending as e:   # not the page's fault: look again at the next check
            print(f"[{sid}] waiting: {e}")
            continue
        except Exception as e:  # one broken page must not stop the others
            state["fails"][sid] = state["fails"].get(sid, 0) + 1
            print(f"[{sid}] failed: {e}", file=sys.stderr)
            if state["fails"][sid] == FAIL_ALERT:
                for chat, name in page["to"].items():
                    extra = " You can remove it with /unwatch." if page.get("user") else ""
                    outbox.append((chat, f"⚠️ I cannot read <b>{esc(name)}</b> for a long time. The site may be down or may have blocked me.{extra}"))
            continue
        if new is None:
            print(f"[{sid}] first look, remembered the current links")
        elif len(new) > SUSPICIOUS:
            print(f"[{sid}] {len(new)} new links at once, treated as a layout change")
            for chat, name in page["to"].items():
                outbox.append((chat, f"ℹ️ <b>{esc(name)}</b> changed its page layout, so I cannot tell what is new. Please open it once: {esc(page['url'])}"))
        elif new:
            print(f"[{sid}] {len(new)} new")
            for chat, name in page["to"].items():
                outbox.append((chat, notice_text(dict(page, name=name), new)))
    for chat, text in outbox:
        if chat in state["chats"] and not tg.send(chat, text):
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
    sys.stdout.reconfigure(line_buffering=True)   # so the Actions log shows lines when they happen
    sites = json.loads(SITES_FILE.read_text("utf-8"))
    state = load_state()
    if any(site.get("js") for site in sites):
        start_browser_install()       # ready within about a minute, while the bot already answers messages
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
