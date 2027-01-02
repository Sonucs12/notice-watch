#!/usr/bin/env python3
"""Checks web pages and sends a Telegram message when a new notice link appears.

Runs from GitHub Actions (see .github/workflows/watch.yml): each run stays alive about 5 minutes and queues the next one. Standard library only.
The Telegram bot itself (buttons, adding pages, the admin dashboard) is the Next.js app in web/ on Vercel. Both share one Upstash Redis
database: see docs/redis-schema.md. This program reads the people and their pages from Redis, checks the pages, sends the alerts and
writes the health of every page back for the dashboard. The common pages are in sites.json.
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
MAX_PER_MESSAGE = 5      # new notices listed per page per run
MAX_OLD = 6              # earlier notices shown under the new ones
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
        elif tag == "iframe" and not self._skip:
            d = dict(attrs)
            if (d.get("data-embed-type") or "").lower() == "pdf":
                self.add_embedded_pdf(d.get("src") or "")

    def add_embedded_pdf(self, src):
        try:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(src).query)
            if query.get("action") != ["get_viewer"]:
                return
            pdf = query.get("file", [""])[0]
            path = urllib.parse.urlsplit(pdf).path
        except ValueError:
            return
        if path.lower().endswith(".pdf"):
            title = urllib.parse.unquote(path.rsplit("/", 1)[-1][:-4]).replace("-", " ")
            self.links.append((pdf, title))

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


IMAGE_URL = re.compile(r"\.(jpe?g|png|gif|webp|svg|ico|bmp|mp4|mp3)($|\?)", re.I)


# Links that are never notices: social networks, share buttons and menu items.
SOCIAL_HOST = re.compile(r"(^|\.)(facebook|fb|instagram|twitter|x|youtube|youtu|linkedin|whatsapp|wa|t|telegram|pinterest|threads|tiktok|snapchat|koo)\.(com|be|me|co|app)$", re.I)
NOISE_TITLE = re.compile(r"^(share|share on .*|photo|photos|video|videos|instagram|youtube|twitter|x|facebook|linkedin|whatsapp|telegram|follow us.*|like us.*|subscribe|"
                         r"home|about( us| afi)?|contact( us)?|login|log in|sign in|register now|menu|search|skip to (main )?content|read more|more|view all|click here|"
                         r"view on (facebook|twitter|instagram|youtube).*|.*\(opens in a new (tab|window)\).*|privacy policy|terms.*|sitemap|welcome address)$", re.I)


def is_noise(url, text):
    host = urllib.parse.urlsplit(url).hostname or ""
    t = " ".join(text.split())
    return bool(SOCIAL_HOST.search(host) or NOISE_TITLE.match(t) or t.startswith("#"))


def extract_links(page, base):
    """Returns {absolute_url: title} for the links on a page, in page order."""
    parser = _Links()
    parser.feed(page)
    found = {}
    for href, text in parser.links:
        url = clean_url(base, href)
        if not url or url.rstrip("/") == base.rstrip("/"):
            continue
        if IMAGE_URL.search(url):
            continue                      # pictures and media are page decoration, not notices
        is_file = bool(re.search(r"\.(pdf|docx?|xlsx?)($|\?)", url, re.I))
        if len(text) < 4 and not is_file:
            continue
        if is_noise(url, text) and not is_file:
            continue                      # social buttons, share links and menu items are not notices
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
            if row.get("source_url") and not IMAGE_URL.search(row["source_url"]):   # pictures are not notices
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


# ---------- Redis (Upstash REST) ----------
class Redis:
    def __init__(self, url, token):
        self.url = url.rstrip("/")
        self.token = token

    def _post(self, path, body):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(), headers={
            "Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        last = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    return json.loads(resp.read())
            except (OSError, ValueError) as err:
                last = err
                time.sleep(1 + attempt)
        raise RuntimeError(f"redis not reachable: {last}")

    def cmd(self, *args):
        out = self._post("", list(args))
        if isinstance(out, dict) and out.get("error"):
            raise RuntimeError("redis: " + str(out["error"]))
        return out.get("result")

    def pipe(self, cmds):
        if not cmds:
            return []
        out = self._post("/pipeline", [list(c) for c in cmds])
        for item in out:
            if item.get("error"):
                raise RuntimeError("redis: " + str(item["error"]))
        return [item.get("result") for item in out]


def pairs(flat):
    flat = flat or []
    return {flat[i]: flat[i + 1] for i in range(0, len(flat) - 1, 2)}


def loads(text, default=None):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def now_ms():
    return int(time.time() * 1000)


def india_day(ms=None):
    t = (ms if ms is not None else now_ms()) / 1000 + 5.5 * 3600
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%d")


def log_cmds(events):
    cmds = []
    for typ, msg, chat in events:
        ev = {"t": now_ms(), "src": "worker", "type": typ, "msg": msg}
        if chat:
            ev["chat"] = chat
        cmds.append(["LPUSH", "nw:log", json.dumps(ev, ensure_ascii=False)])
    if cmds:
        cmds.append(["LTRIM", "nw:log", 0, 299])
    return cmds


def import_old_state(r, state_file=STATE_FILE):
    """Copies the old encrypted-state people and pages into Redis, once."""
    if r.cmd("GET", "nw:imported"):
        return False
    data = loads(state_file.read_text("utf-8")) if state_file.exists() else None
    cmds = []
    if isinstance(data, dict):
        t = now_ms()
        for chat in data.get("chats", []):
            cmds.append(["HSET", "nw:users", chat, json.dumps({"on": True, "first": t, "last": t})])
        for chat, items in (data.get("user_sites") or {}).items():
            for item in items:
                rec = {"id": item["id"], "url": item["url"], "name": item["name"], "pending": False, "added": t}
                cmds.append(["HSET", "nw:pages", item["id"], json.dumps(rec, ensure_ascii=False)])
                cmds.append(["SADD", f"nw:owners:{item['id']}", chat])
                mine = {"name": item["name"], "added": t}
                if item.get("paused"):
                    mine["paused"] = True
                cmds.append(["HSET", f"nw:my:{chat}", item["id"], json.dumps(mine, ensure_ascii=False)])
        for sid, links in (data.get("seen") or {}).items():
            cmds.append(["SET", f"nw:seen:{sid}", json.dumps(links, ensure_ascii=False)])
        cmds += log_cmds([("import", f"copied {len(data.get('chats', []))} people and {sum(len(v) for v in (data.get('user_sites') or {}).values())} added pages from the old saved data", None)])
    cmds += [["INCR", "nw:rev"], ["SET", "nw:imported", "1"]]
    for i in range(0, len(cmds), 100):
        r.pipe(cmds[i:i + 100])
    return bool(isinstance(data, dict))


class Config:
    """The people and pages the web app saved in Redis, reloaded only when nw:rev changes."""

    def __init__(self, r):
        self.r = r
        self.rev = None
        self.users = {}      # chat -> {"on": bool}
        self.pages = {}      # id -> {"id","url","name","pending","told"}
        self.owners = {}     # id -> {chat: {"name","paused"}}

    def refresh(self):
        rev = self.r.cmd("GET", "nw:rev")
        if rev == self.rev and self.rev is not None:
            return False
        users = {int(k): loads(v, {}) for k, v in pairs(self.r.cmd("HGETALL", "nw:users")).items()}
        pages = {k: loads(v, {}) for k, v in pairs(self.r.cmd("HGETALL", "nw:pages")).items()}
        ids = list(pages)
        owner_sets = self.r.pipe([["SMEMBERS", f"nw:owners:{i}"] for i in ids])
        lookups = [(i, c) for i, chats in zip(ids, owner_sets) for c in chats or []]
        mine = self.r.pipe([["HGET", f"nw:my:{c}", i] for i, c in lookups])
        owners = {i: {} for i in ids}
        for (i, c), raw in zip(lookups, mine):
            entry = loads(raw)
            if entry is not None:
                owners[i][int(c)] = entry
        self.users, self.pages, self.owners, self.rev = users, pages, owners, rev
        return True

    def on(self):
        return {c for c, u in self.users.items() if u.get("on")}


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


def esc(text):
    return html.escape(str(text), quote=True)



# ---------- checking ----------
def fill_year(url):
    """A page address may contain {year}: AFI keeps one circulars list per year."""
    return url.replace("{year}", india_day()[:4])


def watch_url_key(url):
    parts = urllib.parse.urlsplit(url)
    return parts.netloc.lower().removeprefix("www."), parts.path.rstrip("/"), parts.query


def watch_list(config, sites):
    """Every page to check, with who gets its alerts: {"id", "name", "url", "to": {chat: name shown to that chat}}.
    Common pages go to every person with alerts on. A page somebody added goes only to its owners (under their own name for it)."""
    on = config.on()
    pages = [dict(s, url=fill_year(s["url"]), scope="common", to={c: s["name"] for c in on}) for s in sites]
    common_urls = {watch_url_key(page["url"]) for page in pages}
    added = []
    for sid, rec in config.pages.items():
        to = {c: e.get("name") or rec.get("name", sid) for c, e in config.owners.get(sid, {}).items() if c in on and not e.get("paused")}
        if to and watch_url_key(rec["url"]) not in common_urls:
            added.append({"id": sid, "name": rec.get("name", sid), "url": rec["url"], "user": True, "scope": "user", "pending": rec.get("pending", False), "told": rec.get("told", False), "to": to})
    return pages + added[:MAX_USER_PAGES]


BLOCKED_CODES = (403, 429, 503)


def classify(err):
    """(status, http code, short reason) for a failed read."""
    if isinstance(err, urllib.error.HTTPError):
        return ("blocked" if err.code in BLOCKED_CODES else "error"), err.code, f"HTTP {err.code}"
    return "error", None, str(err)[:160] or type(err).__name__


def check_site(site, seen, current):
    """Returns (new, merged): new is a list of (url, title) that are new, or None on the first look (baseline)."""
    if not current and site.get("kind") != "wp-media":      # an upload feed can be empty; a normal page with no links is a problem
        raise ValueError("no links found on the page (see the log line above for why)")
    known = seen.get(site["id"])
    known_set = set(known or [])
    merged = ((known or []) + [u for u in current if u not in known_set])[-MAX_SEEN:]
    if known is None:
        return None, merged
    return [(u, t) for u, t in current.items() if u not in known_set], merged


def page_label(url):
    parts = urllib.parse.urlsplit(url)
    label = (parts.hostname or url).removeprefix("www.") + (parts.path.rstrip("/") if parts.path != "/" else "")
    return label if len(label) <= 55 else label[:52] + "..."


def notice_text(site, new, old=()):
    """Site name, how many notices are new, the new ones (each after a pointing hand), the earlier ones, then the page they were found on."""
    page = site.get("view") or site["url"]
    n = len(new)
    title = "1 new notice published" if n == 1 else f"{n} new notices published"
    lines = [f"🆕 <b>{html.escape(site['name'])}</b>", "", f"📢 <b>{title}</b>", ""]
    for url, text in new[:MAX_PER_MESSAGE]:
        lines += [f"👉 <a href=\"{html.escape(url, quote=True)}\">{html.escape(text[:200])}</a>", ""]
    if n > MAX_PER_MESSAGE:
        lines += [f"➕ {n - MAX_PER_MESSAGE} more new on the page", ""]
    old = list(old)[:MAX_OLD]
    if old:
        lines += ["🗂 <b>Earlier notices</b>"]
        lines += [f"▫️ <a href=\"{html.escape(url, quote=True)}\">{html.escape(text[:120])}</a>" for url, text in old]
        lines.append("")
    lines.append(f"📍 Found on page: <a href=\"{html.escape(page, quote=True)}\">{html.escape(page_label(page))}</a>")
    return "\n".join(lines)


def read_all(pages):
    """Reads the pages a few at a time. Returns {id: (links, error, seconds)}."""
    def one(page):
        began = time.time()
        try:
            return page["id"], read_site(page), None, time.time() - began
        except Exception as err:
            return page["id"], None, err, time.time() - began
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return {sid: (cur, err, took) for sid, cur, err, took in pool.map(one, pages)}



class Worker:
    """One checker: reads the people and pages from Redis, checks the pages, sends alerts, writes page health for the dashboard."""

    def __init__(self, r, tg, sites, run_id=""):
        self.r, self.tg, self.sites = r, tg, sites
        self.config = Config(r)
        self.seen = {}                # id -> list of links (loaded when first needed)
        self.health = {}              # id -> health record
        self.published = None
        self.run_id = run_id or str(int(time.time()))
        self.loaded = False

    def load(self):
        self.health = {k: loads(v, {}) for k, v in pairs(self.r.cmd("HGETALL", "nw:health")).items()}
        self.loaded = True

    def need_seen(self, ids):
        missing = [i for i in ids if i not in self.seen]
        for i, raw in zip(missing, self.r.pipe([["GET", f"nw:seen:{i}"] for i in missing])):
            self.seen[i] = loads(raw) if raw else None

    def cycle(self):
        """Looks at every page once and tells the right people about new links. Returns the number of messages sent."""
        if not self.loaded:
            self.load()
        started = time.time()
        self.config.refresh()
        common = [{k: (fill_year(s[k]) if k == "url" else s[k]) for k in ("id", "name", "url", "view") if k in s} for s in self.sites]
        writes = []
        if common != self.published:
            writes.append(["SET", "nw:common", json.dumps(common, ensure_ascii=False)])
            self.published = common
        pages = watch_list(self.config, self.sites)
        self.need_seen([p["id"] for p in pages])
        self.r.pipe(writes + [["HSET", "nw:worker", "phase", "checking", "started", now_ms(), "run", self.run_id,
                               "checking", json.dumps([{"id": p["id"], "url": p["url"]} for p in pages])]])
        results = read_all(pages)
        outbox, events, writes, changed = [], [], [], set()
        stamp = now_ms()
        for page in pages:
            sid = page["id"]
            current, err, took = results[sid]
            health = self.health.setdefault(sid, {"fails": 0, "last_ok": None})
            health.update(id=sid, name=page["name"], url=page["url"], kind=page.get("scope", "common"), watchers=len(page["to"]), last_try=stamp,
                          rendered=bool(page.get("js") or sid in _render_ids), ms=int(took * 1000))
            before = health.get("status")
            try:
                if err:
                    raise err
                new, merged = check_site(page, self.seen, current)
            except BrowserPending as e:   # not the page's fault: look again at the next check
                health.update(status="js", error=str(e)[:160])
                print(f"[{sid}] waiting: {e}")
                continue
            except Exception as e:        # one broken page must not stop the others
                if page.get("optional") and isinstance(e, urllib.error.HTTPError) and e.code == 404:
                    health.update(status="pending", http=404, error="not published yet", fails=0)   # e.g. next year's list before it exists
                    print(f"[{sid}] not published yet")
                    continue
                status, code, reason = classify(e)
                health.update(status=status, http=code, error=reason, fails=health.get("fails", 0) + 1)
                print(f"[{sid}] failed: {e}", file=sys.stderr)
                if before in (None, "ok", "pending"):
                    events.append(("down", f"{page['name']}: {reason}", None))
                if health["fails"] == FAIL_ALERT:
                    for chat, name in page["to"].items():
                        extra = " You can remove it with /unwatch." if page.get("user") else ""
                        outbox.append((chat, f"⚠️ I cannot read <b>{esc(name)}</b> for a long time. The site may be down or may have blocked me.{extra}"))
                rec = self.config.pages.get(sid)
                if page.get("pending") and not page.get("told") and health["fails"] == 3 and rec:
                    for chat, name in page["to"].items():
                        outbox.append((chat, f"❌ I could not read <b>{esc(name)}</b> ({esc(reason)}). The site may block me or need a login. Remove it with /unwatch if you do not need it."))
                    rec["told"] = True
                    writes += [["HSET", "nw:pages", sid, json.dumps(rec, ensure_ascii=False)], ["INCR", "nw:rev"]]
                continue
            if before in ("blocked", "error", "js"):
                events.append(("recovered", page["name"], None))
            health.update(status="ok", http=200, error=None, fails=0, last_ok=stamp, links=len(current))
            if self.seen.get(sid) != merged:
                self.seen[sid] = merged
                changed.add(sid)
            rec = self.config.pages.get(sid)
            if page.get("pending") and rec:
                for chat, name in page["to"].items():
                    outbox.append((chat, f"✅ Now watching <b>{esc(name)}</b>. I found {len(current)} links and remembered them. I message you only when a <b>NEW</b> link appears."))
                rec["pending"] = False
                writes += [["HSET", "nw:pages", sid, json.dumps(rec, ensure_ascii=False)], ["INCR", "nw:rev"]]
                events.append(("watching", f"{page['name']}: {len(current)} links", None))
            elif new is None:
                print(f"[{sid}] first look, remembered the current links")
            elif len(new) > SUSPICIOUS:
                print(f"[{sid}] {len(new)} new links at once, treated as a layout change")
                events.append(("layout", f"{page['name']}: {len(new)} new links at once", None))
                for chat, name in page["to"].items():
                    outbox.append((chat, f"ℹ️ <b>{esc(name)}</b> changed its page layout, so I cannot tell what is new. Please open it once: {esc(page['url'])}"))
            elif new:
                print(f"[{sid}] {len(new)} new")
                events.append(("alert", f"{page['name']}: {len(new)} new, sent to {len(page['to'])}", None))
                fresh = {u for u, _ in new}
                earlier = [(u, t) for u, t in current.items() if u not in fresh][:MAX_OLD]
                for chat, name in page["to"].items():
                    outbox.append((chat, notice_text(dict(page, name=name), new, earlier)))
        sent = 0
        for chat, text in outbox:
            if self.tg.send(chat, text):
                sent += 1
            else:                         # the person blocked the bot: stop sending to them
                user = self.config.users.get(chat) or {}
                user["on"] = False
                self.config.users[chat] = user
                writes += [["HSET", "nw:users", chat, json.dumps(user)], ["INCR", "nw:rev"]]
                events.append(("blocked_bot", "a person blocked the bot, alerts turned off", chat))
        live = {p["id"] for p in pages}
        stale = [i for i in self.health if i not in live]
        for i in stale:
            self.health.pop(i, None)
        writes += [["SET", f"nw:seen:{i}", json.dumps(self.seen[i], ensure_ascii=False)] for i in changed]
        if pages:
            writes.append(["HSET", "nw:health"] + [x for p in pages for x in (p["id"], json.dumps(self.health[p["id"]], ensure_ascii=False))])
        if stale:
            writes.append(["HDEL", "nw:health"] + stale)
        if sent:
            writes += [["HINCRBY", "nw:stats", "alerts_total", sent], ["HINCRBY", "nw:stats", "alerts_" + india_day(), sent]]
        writes += log_cmds(events)
        writes.append(["HSET", "nw:worker", "phase", "idle", "last_check", now_ms(), "cycle_ms", int((time.time() - started) * 1000), "checking", "[]"])
        for i in range(0, len(writes), 100):
            self.r.pipe(writes[i:i + 100])
        return sent


def serve(worker, seconds, check_every, clock=time.monotonic, sleep=time.sleep):
    """Stays alive for `seconds` and checks the pages every `check_every` seconds."""
    end = clock() + seconds
    sent = 0
    while True:
        begin = clock()
        try:
            sent += worker.cycle()
        except Exception as err:          # Redis or network trouble: try again at the next check
            print(f"check failed: {type(err).__name__}: {err}", file=sys.stderr)
        wait = check_every - (clock() - begin)
        if clock() + max(wait, 0) >= end - 5:
            break
        sleep(max(wait, 1))
    return sent


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    url, key = os.environ.get("UPSTASH_REDIS_REST_URL", "").strip(), os.environ.get("UPSTASH_REDIS_REST_TOKEN", "").strip()
    if not token or not url or not key:
        sys.exit("TELEGRAM_BOT_TOKEN, UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN must be set")
    sys.stdout.reconfigure(line_buffering=True)   # so the Actions log shows lines when they happen
    sites = json.loads(SITES_FILE.read_text("utf-8"))
    r = Redis(url, key)
    if import_old_state(r):
        print("copied the old saved people and pages into Redis")
    if any(site.get("js") for site in sites):
        start_browser_install()       # ready within about a minute
    worker = Worker(r, Telegram(token), sites, os.environ.get("GITHUB_RUN_ID", ""))
    live = int(os.environ.get("LIVE_SECONDS", "0") or 0)
    count = serve(worker, live, int(os.environ.get("CHECK_EVERY", "60"))) if live > 0 else worker.cycle()
    print(f"done, {count} message(s), {len(worker.config.on())} subscriber(s)")


if __name__ == "__main__":
    main()
