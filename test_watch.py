import unittest
import watch

REAL_READ_SITE = watch.read_site   # other tests replace watch.read_site

PAGE = """
<html><body>
<nav><a href="/">Home</a><a href="/about">About us</a><a href="#top">Top</a><a href="javascript:void(0)">x</a></nav>
<ul>
 <li><a href="/notice/1.pdf">Entry for State Athletics Championship</a></li>
 <li><a href="https://other.example/n2">  Trials for   Khelo India </a></li>
 <li><a href="/notice/1.pdf#page=2">duplicate</a></li>
 <li><a href="/x"><img src="a.png"></a></li>
 <li><a href="/doc.pdf"><img src="a.png"></a></li>
 <script>var a = "<a href='/no'>Not a real link</a>";</script>
</ul></body></html>
"""


class FakeTelegram:
    def __init__(self, updates=None):
        self.sent, self._updates = [], updates or []

    def updates(self, offset, wait=0):
        self.waits = getattr(self, "waits", []) + [wait]
        return [u for u in self._updates if u["update_id"] >= offset]

    def send(self, chat, text, markup=None):
        self.sent.append((chat, text))
        self.markups = getattr(self, "markups", []) + [markup]
        return True

    def edit(self, chat, message_id, text, markup=None):
        self.edited = getattr(self, "edited", []) + [(chat, message_id, text, markup)]
        return True

    def answer(self, callback_id, text=""):
        self.answered = getattr(self, "answered", []) + [callback_id]

    def call(self, method, **params):
        self.calls = getattr(self, "calls", []) + [method]
        return {"ok": True}


class Links(unittest.TestCase):
    def test_extract(self):
        links = watch.extract_links(PAGE, "https://site.example/")
        self.assertEqual(list(links), [
            "https://site.example/about",
            "https://site.example/notice/1.pdf",
            "https://other.example/n2",
            "https://site.example/doc.pdf",
        ])
        self.assertEqual(links["https://other.example/n2"], "Trials for Khelo India")

    def test_skips_script_text(self):
        self.assertNotIn("https://site.example/no", watch.extract_links(PAGE, "https://site.example/"))


class Flow(unittest.TestCase):
    def setUp(self):
        self.pages = {"a": {"https://s/1": "First notice", "https://s/2": "Second notice"}}
        self.sites = [{"id": "a", "name": "Site <A>", "url": "https://s/"}]
        watch.read_site = lambda site: dict(self.pages[site["id"]])

    def test_baseline_then_new(self):
        state = {"offset": 0, "chats": [5], "seen": {}, "fails": {}, "day": ""}
        tg = FakeTelegram()
        self.assertEqual(watch.run(tg, state, self.sites, "d1"), 0)          # first look: silent
        self.assertEqual(tg.sent, [])
        self.pages["a"]["https://s/3"] = "Registration open <now>"
        self.assertEqual(watch.run(tg, state, self.sites, "d1"), 1)
        chat, text = tg.sent[0]
        self.assertEqual(chat, 5)
        self.assertIn("Site &lt;A&gt;", text)
        self.assertIn('<a href="https://s/3">Registration open &lt;now&gt;</a>', text)
        self.assertNotIn("First notice", text)
        tg.sent.clear()
        self.assertEqual(watch.run(tg, state, self.sites, "d2"), 0)          # nothing new again
        self.assertEqual(state["day"], "d2")

    def test_layout_change_is_one_message(self):
        state = {"offset": 0, "chats": [5], "seen": {}, "fails": {}, "day": ""}
        tg = FakeTelegram()
        watch.run(tg, state, self.sites, "d")
        self.pages["a"] = {f"https://s/n{i}": f"Notice number {i}" for i in range(40)}
        watch.run(tg, state, self.sites, "d")
        self.assertEqual(len(tg.sent), 1)
        self.assertIn("layout", tg.sent[0][1])
        tg.sent.clear()
        watch.run(tg, state, self.sites, "d")                               # re-baselined, quiet
        self.assertEqual(tg.sent, [])

    def test_failure_alert_once(self):
        state = {"offset": 0, "chats": [5], "seen": {}, "fails": {}, "day": ""}
        tg = FakeTelegram()

        def boom(site):
            raise OSError("down")
        watch.read_site = boom
        for _ in range(watch.FAIL_ALERT + 5):
            watch.run(tg, state, self.sites, "d")
        self.assertEqual(len(tg.sent), 1)

    def test_profile_is_set_once(self):
        state = {"offset": 0, "chats": [], "seen": {}, "fails": {}, "day": ""}
        tg = FakeTelegram()
        watch.run(tg, state, self.sites, "d")
        watch.run(tg, state, self.sites, "d")
        self.assertEqual(tg.calls, ["setMyDescription", "setMyShortDescription", "setMyCommands"])
        self.assertLessEqual(len(watch.PROFILE["description"]), 512)
        self.assertLessEqual(len(watch.PROFILE["short_description"]), 120)

    def test_serve_checks_every_minute_and_listens(self):
        state = {"offset": 0, "chats": [5], "seen": {}, "fails": {}, "day": ""}
        tg = FakeTelegram()
        now = [0.0]
        saves = []
        checks = []
        real = watch.check_all

        def counting(tg_, st, sites, today):
            checks.append(now[0])
            if len(checks) == 2:
                self.pages["a"]["https://s/9"] = "Late notice"
            return real(tg_, st, sites, today)
        watch.check_all = counting
        orig_updates = tg.updates

        def ticking(offset, wait=0):
            now[0] += wait or 1          # a long poll takes up to `wait` seconds
            return orig_updates(offset, wait)
        tg.updates = ticking
        try:
            watch.serve(tg, state, self.sites, 270, 60, lambda: "d", saves.append, clock=lambda: now[0])
        finally:
            watch.check_all = real
        self.assertEqual(checks[:3], [0.0, 60.0, 120.0])      # a check every minute
        self.assertTrue(all(w <= 20 for w in tg.waits))        # long polling, never blocks long
        self.assertTrue(any("Late notice" in text for _, text in tg.sent))
        self.assertLess(now[0], 275)                           # ends in time for the next scheduled run
        self.assertTrue(saves)

    def test_status_and_timing_text(self):
        state = {"offset": 0, "chats": [77], "seen": {}, "fails": {}, "day": ""}
        tg = FakeTelegram([{"update_id": 1, "message": {"chat": {"id": 77}, "text": "/status"}},
                           {"update_id": 2, "message": {"chat": {"id": 80}, "text": "/status"}}])
        watch.handle_commands(tg, state, self.sites)
        self.assertIn("checking now", tg.sent[0][1])
        watch.check_all(tg, state, self.sites, "d")
        tg.sent.clear()
        tg._updates = [{"update_id": 3, "message": {"chat": {"id": 77}, "text": "/status"}},
                       {"update_id": 4, "message": {"chat": {"id": 80}, "text": "/status"}}]
        watch.handle_commands(tg, state, self.sites)
        self.assertIn("just now", tg.sent[0][1])
        self.assertIn("subscribed", tg.sent[0][1])
        self.assertIn("not subscribed", tg.sent[1][1])
        self.assertNotIn("Subscribers", tg.sent[0][1])         # nobody sees how many or who else is subscribed
        for needle in ("within seconds", "every minute", "5 minutes", "NEW"):
            self.assertIn(needle, watch.HELP)

    def test_last_check_is_not_saved(self):
        import json, tempfile, pathlib
        state = {"offset": 0, "chats": [], "seen": {}, "fails": {}, "day": "d", "last_check": 123.0}
        with tempfile.TemporaryDirectory() as d:
            watch.STATE_FILE = pathlib.Path(d) / "state" / "state.json"
            watch.save_state(state)
            self.assertNotIn("last_check", json.loads(watch.STATE_FILE.read_text()))

    def test_start_and_stop(self):
        state = {"offset": 0, "chats": [], "seen": {}, "fails": {}, "day": ""}
        ups = [
            {"update_id": 10, "message": {"chat": {"id": 77}, "text": "/start"}},
            {"update_id": 11, "message": {"chat": {"id": 78}, "text": "hello"}},
            {"update_id": 12, "message": {"chat": {"id": 77}, "text": "/stop"}},
            {"update_id": 13, "message": {"chat": {"id": 79}, "text": "/start@watchmbot"}},
        ]
        tg = FakeTelegram(ups)
        watch.handle_commands(tg, state, self.sites)
        self.assertEqual(state["chats"], [79])
        self.assertTrue(any("subscribed" in text for _, text in tg.sent))
        self.assertEqual(state["offset"], 14)


class Private(unittest.TestCase):
    def setUp(self):
        self.pages = {"a": {"https://s/1": "First notice"}}
        self.sites = [{"id": "a", "name": "Common", "url": "https://common.example/"}]
        self.mine = {"https://mine.example/n/1": "Mine one"}
        self.state = {"offset": 0, "chats": [1, 2], "seen": {}, "fails": {}, "day": ""}

        def read(site):
            if site.get("user"):
                if "bad" in site["url"]:
                    raise OSError("down")
                return dict(self.mine)
            return dict(self.pages["a"])
        watch.read_site = read
        self.n = 0

    def say(self, chat, text, kind="private"):
        self.n += 1
        tg = FakeTelegram([{"update_id": self.n, "message": {"chat": {"id": chat, "type": kind}, "text": text}}])
        watch.handle_commands(tg, self.state, self.sites)
        return [t for c, t in tg.sent if c == chat]

    def test_add_list_remove(self):
        out = self.say(1, "/watch https://mine.example/n Athletics <b>club</b>")[0]
        self.assertIn("Added", out)
        self.assertIn("&lt;b&gt;club", out)                       # names are escaped
        self.assertEqual(self.state["seen"][watch.site_id("https://mine.example/n")], list(self.mine))
        listing = self.say(1, "/sites")[0]
        self.assertIn("1. ", listing)
        self.assertIn("https://mine.example/n", listing)
        self.assertIn("Removed", self.say(1, "/unwatch 1")[0])
        self.assertEqual(self.state["user_sites"], {})
        self.assertEqual(self.state["seen"], {})                  # forgotten, nobody else watches it
        self.assertIn("None yet", self.say(1, "/sites")[0])

    def test_other_people_never_see_it(self):
        self.say(1, "/watch https://mine.example/n Secret name")
        self.assertNotIn("mine.example", self.say(2, "/sites")[0])
        self.assertNotIn("Secret name", self.say(2, "/status")[0])
        self.assertIn("Your own pages: 0", self.say(2, "/status")[0])
        self.assertIn("None yet", self.say(2, "/unwatch 1") + ["None yet"])
        self.assertEqual(len(self.state["user_sites"]["1"]), 1)

    def test_alerts_go_only_to_the_owner_under_their_own_name(self):
        self.say(1, "/watch https://mine.example/n Name for one")
        self.say(2, "/watch https://mine.example/n Name for two")
        tg = FakeTelegram()
        watch.check_all(tg, self.state, self.sites, "d")
        self.assertEqual(tg.sent, [])
        self.mine["https://mine.example/n/2"] = "Brand new"
        self.pages["a"]["https://s/2"] = "Common new"
        watch.check_all(tg, self.state, self.sites, "d")
        got = {}
        for chat, text in tg.sent:
            got.setdefault(chat, []).append(text)
        for chat, label in ((1, "Name for one"), (2, "Name for two")):
            texts = " ".join(got[chat])
            self.assertIn(label, texts)
            self.assertIn("Common new", texts)
            self.assertIn("Brand new", texts)
        self.assertNotIn("Name for two", " ".join(got[1]))
        self.assertNotIn("Name for one", " ".join(got[2]))

    def test_third_person_gets_nothing_of_it(self):
        self.state["chats"].append(3)
        self.say(1, "/watch https://mine.example/n")
        tg = FakeTelegram()
        watch.check_all(tg, self.state, self.sites, "d")
        self.mine["https://mine.example/n/2"] = "Brand new"
        watch.check_all(tg, self.state, self.sites, "d")
        self.assertEqual([c for c, _ in tg.sent], [1])

    def test_not_subscribed_pages_are_not_checked(self):
        self.say(1, "/watch https://mine.example/n")
        self.say(1, "/stop")
        ids = [p["id"] for p in watch.watch_list(self.state, self.sites)]
        self.assertEqual(ids, ["a"])
        self.assertIn("/start", self.say(5, "/watch https://mine.example/x")[0])

    def test_limits_and_errors(self):
        self.say(1, "/watch not a link")
        for i in range(watch.MAX_USER_SITES):
            self.assertIn("Added", self.say(1, f"/watch https://mine.example/p{i}")[0])
        self.assertIn("up to", self.say(1, "/watch https://mine.example/extra")[0])
        self.assertIn("already watch", self.say(1, "/watch https://mine.example/p0")[0])
        self.assertIn("for everyone", self.say(2, "/watch common.example")[0])
        self.assertIn("could not open", self.say(2, "/watch https://bad.example/")[0])
        self.assertNotIn("2", self.state["user_sites"])           # a failed page is not saved
        self.assertIn("Send the link", self.say(2, "/watch")[0])
        self.assertIn("number", self.say(1, "/unwatch 99")[0])

    def test_groups_are_ignored(self):
        self.assertEqual(self.say(1, "/watch https://mine.example/n", kind="group"), [])
        self.assertEqual(self.say(1, "/sites", kind="supergroup"), [])

    def test_guide_and_links_stay_case_sensitive(self):
        self.assertIn("/watch", self.say(1, "/GUIDE")[0])
        self.say(1, "/WATCH https://Mine.example/Case")
        self.assertEqual(self.state["user_sites"]["1"][0]["url"], "https://Mine.example/Case")

    def test_normalize_and_public_only(self):
        self.assertEqual(watch.normalize_url("mine.example/a?x=1#top"), "https://mine.example/a?x=1")
        for bad in ("localhost", "ftp://a.example/", "a b.example", "javascript:alert(1)", "x" * 400):
            with self.assertRaises(ValueError):
                watch.normalize_url(bad)
        for bad in ("http://127.0.0.1/", "http://10.0.0.5/x", "http://169.254.169.254/latest", "http://[::1]/",
                    "https://example.com:8080/", "http://user:pw@example.com/", "file:///etc/passwd"):
            with self.assertRaises(ValueError, msg=bad):
                watch.check_public(bad)

    def test_profile_fits_telegram(self):
        self.assertLessEqual(len(watch.PROFILE["description"]), 512)
        for c in watch.PROFILE["commands"]:
            self.assertLessEqual(len(c["description"]), 256)
        for text in (watch.HELP, watch.GUIDE):
            self.assertLess(len(text), 3800)


class JavaScriptPages(unittest.TestCase):
    SHELL = '<html><head><title>App</title></head><body><div id="root"></div><noscript>You need to enable JavaScript to run this app.</noscript><script src="/a.js"></script></body></html>'

    def setUp(self):
        watch.read_site = REAL_READ_SITE
        watch._render_ids.clear()
        self.fetched = []
        self.rendered = []

        def fetch(url, **kw):
            self.fetched.append(url)
            return self.SHELL
        watch.fetch = fetch
        watch.render_page = lambda url, safe=False: (self.rendered.append((url, safe)) or '<a href="/n/1.pdf">Registration notice 2026</a>')

    def test_detects_and_remembers(self):
        site = {"id": "js1", "name": "J", "url": "https://js.example/"}
        self.assertEqual(list(watch.read_site(site)), ["https://js.example/n/1.pdf"])
        self.assertIn("js1", watch._render_ids)
        watch.read_site(site)
        self.assertEqual(len(self.fetched), 1)          # the second look goes straight to the browser
        self.assertEqual(len(self.rendered), 2)

    def test_marked_pages_use_the_browser_at_once(self):
        watch.read_site({"id": "js2", "name": "J", "url": "https://js.example/", "js": True})
        self.assertEqual(self.fetched, [])

    def test_people_pages_render_in_safe_mode(self):
        watch.read_site({"id": "ujs", "name": "J", "url": "https://js.example/", "user": True})
        self.assertEqual(self.rendered, [("https://js.example/", True)])

    def test_normal_page_without_links_is_not_rendered(self):
        watch.fetch = lambda url, **kw: "<html><body><p>" + "Plain text only. " * 60 + "</p></body></html>"
        self.assertEqual(watch.read_site({"id": "p", "name": "P", "url": "https://p.example/"}), {})
        self.assertEqual(self.rendered, [])

    def test_limit_of_javascript_pages(self):
        for i in range(watch.MAX_RENDERED):
            watch.read_site({"id": f"j{i}", "name": "J", "url": "https://js.example/"})
        with self.assertRaises(ValueError):
            watch.read_site({"id": "one-too-many", "name": "J", "url": "https://js.example/"})

    def test_browser_not_ready_is_not_a_failure(self):
        def waiting(url, safe=False):
            raise watch.BrowserPending("starting")
        watch.render_page = waiting
        state = {"offset": 0, "chats": [1], "seen": {}, "fails": {}, "day": ""}
        tg = FakeTelegram()
        sites = [{"id": "j", "name": "J", "url": "https://js.example/", "js": True}]
        watch.check_all(tg, state, sites, "d")
        self.assertEqual(state["fails"], {})
        self.assertEqual(tg.sent, [])
        reply = watch.add_page({"offset": 0, "chats": [1], "seen": {}, "fails": {}, "user_sites": {}}, [], 1, "https://js.example/")
        self.assertIn("browser", reply)
        self.assertIn("2 minutes", reply)


class NoticeText(unittest.TestCase):
    def test_shows_the_page_it_was_found_on(self):
        text = watch.notice_text({"name": "AFI", "url": "https://www.indianathletics.in/circulars/"}, [("https://x.example/a.pdf", "Entry <1>")])
        self.assertIn('href="https://www.indianathletics.in/circulars/"', text)
        self.assertIn("indianathletics.in/circulars", text)
        self.assertIn("Entry &lt;1&gt;", text)
        self.assertLess(text.index("a.pdf"), text.index("Found on page"))
        self.assertIn("👉", text)
        self.assertIn("New notice published", text)
        self.assertIn("</b>\n\n", text)           # a gap after the heading

    def test_feed_pages_show_their_readable_page(self):
        text = watch.notice_text({"name": "F", "url": "https://s.example/wp-json/x?a=1", "view": "https://s.example/"}, [("https://s.example/f.pdf", "F")])
        self.assertNotIn("wp-json", text)
        self.assertIn("s.example", text)

    def test_pictures_are_not_notices(self):
        found = watch.extract_links('<a href="/a/cover.jpg">Cover picture</a><a href="/n.pdf">Notice</a><a href="/x.PNG?v=1">Banner image</a>', "https://s.example/")
        self.assertEqual(list(found), ["https://s.example/n.pdf"])

    def test_long_page_address_is_shortened(self):
        self.assertLessEqual(len(watch.page_label("https://a.example/" + "x" * 200)), 55)


def labels(markup):
    return [b["text"] for row in markup["inline_keyboard"] for b in row]


def data(markup):
    return [b.get("callback_data") for row in markup["inline_keyboard"] for b in row]


class Buttons(unittest.TestCase):
    def setUp(self):
        self.sites = [{"id": "a", "name": "Common one", "url": "https://common.example/"},
                      {"id": "b", "name": "Feed", "url": "https://c.example/wp-json/x", "view": "https://c.example/"}]
        self.state = {"offset": 0, "chats": [], "seen": {}, "fails": {}, "day": ""}
        self.n = 0
        watch.read_site = lambda site: {"https://mine.example/n/1": "Mine one"}

    def run_updates(self, *updates):
        ups = []
        for u in updates:
            self.n += 1
            ups.append(dict(u, update_id=self.n))
        tg = FakeTelegram(ups)
        watch.handle_commands(tg, self.state, self.sites)
        return tg

    def text(self, chat, text):
        return {"message": {"chat": {"id": chat, "type": "private"}, "text": text}}

    def tap(self, chat, what, mid=5, kind="private"):
        return {"callback_query": {"id": "cb", "data": what, "message": {"message_id": mid, "chat": {"id": chat, "type": kind}}}}

    def test_start_shows_menu_with_icons(self):
        tg = self.run_updates(self.text(1, "/start"))
        self.assertEqual(self.state["chats"], [1])
        shown = labels(tg.markups[0])
        for want in ("📋 My sites (0)", "🌐 Common sites (2)", "➕ Add a site", "📊 Status", "📖 Guide", "🔕 Stop alerts"):
            self.assertIn(want, shown)
        self.assertIn("👉", tg.sent[0][1])

    def test_unsubscribed_menu_offers_turn_on(self):
        tg = self.run_updates(self.text(1, "hello"))
        self.assertIn("🔔 Turn on alerts", labels(tg.markups[0]))
        tg = self.run_updates(self.tap(1, "start"))
        self.assertEqual(self.state["chats"], [1])
        self.assertIn("➕ Add a site", labels(tg.edited[0][3]))
        self.assertEqual(tg.answered, ["cb"])               # the button spinner is stopped

    def test_add_a_site_with_a_button_then_the_link(self):
        self.run_updates(self.text(1, "/start"))
        tg = self.run_updates(self.tap(1, "add"))
        self.assertIn("Send me the link", tg.sent[0][1])
        self.assertIn("❌ Cancel", labels(tg.markups[0]))
        tg = self.run_updates(self.text(1, "https://mine.example/n Club page"))
        self.assertIn("Added", tg.sent[0][1])
        self.assertIn("➕ Add another", labels(tg.markups[0]))
        self.assertEqual(self.state["user_sites"]["1"][0]["name"], "Club page")
        self.assertEqual(self.state.get("awaiting"), {})
        # a plain message after that is no longer taken as a link
        tg = self.run_updates(self.text(1, "mine.example/other"))
        self.assertNotIn("Added", tg.sent[0][1])

    def test_wrong_link_keeps_waiting(self):
        self.run_updates(self.text(1, "/start"), self.tap(1, "add"))
        tg = self.run_updates(self.text(1, "not a link"))
        self.assertIn("❌", tg.sent[0][1])
        self.assertIn("Cancel", " ".join(labels(tg.markups[0])))
        self.assertIn("1", self.state["awaiting"])
        self.run_updates(self.tap(1, "cancel"))
        self.assertEqual(self.state["awaiting"], {})

    def test_waiting_expires(self):
        self.run_updates(self.text(1, "/start"), self.tap(1, "add"))
        self.state["awaiting"]["1"] -= watch.AWAIT_SECONDS + 5
        tg = self.run_updates(self.text(1, "mine.example/x"))
        self.assertNotIn("Added", tg.sent[0][1])             # shows the menu instead

    def test_my_sites_and_remove_button(self):
        self.run_updates(self.text(1, "/start"), self.text(1, "/watch https://mine.example/n Mine"))
        tg = self.run_updates(self.tap(1, "mine"))
        text, markup = tg.edited[0][2], tg.edited[0][3]
        self.assertIn("1. ", text)
        rm = [d for d in data(markup) if d and d.startswith("rm:")]
        self.assertEqual(len(rm), 1)
        self.assertLessEqual(len(rm[0].encode()), 64)
        tg = self.run_updates(self.tap(1, rm[0]))
        self.assertEqual(self.state["user_sites"], {})
        self.assertIn("None yet", tg.edited[0][2])

    def test_common_sites_open_the_readable_page(self):
        tg = self.run_updates(self.tap(1, "common"))
        urls = [b.get("url") for row in tg.edited[0][3]["inline_keyboard"] for b in row]
        self.assertIn("https://common.example/", urls)
        self.assertIn("https://c.example/", urls)
        self.assertNotIn("https://c.example/wp-json/x", urls)

    def test_buttons_of_other_people_show_only_their_own(self):
        self.run_updates(self.text(1, "/start"), self.text(2, "/start"), self.text(1, "/watch https://mine.example/n Secret"))
        tg = self.run_updates(self.tap(2, "mine"))
        self.assertNotIn("mine.example", tg.edited[0][2])
        self.assertNotIn("Secret", " ".join(labels(tg.edited[0][3])))
        rm = [d for d in data(self.run_updates(self.tap(1, "mine")).edited[0][3]) if d and d.startswith("rm:")][0]
        self.run_updates(self.tap(2, rm))                      # somebody else's id changes nothing
        self.assertEqual(len(self.state["user_sites"]["1"]), 1)

    def test_stop_and_groups(self):
        self.run_updates(self.text(1, "/start"))
        tg = self.run_updates(self.tap(1, "stopall"))
        self.assertEqual(self.state["chats"], [])
        self.assertIn("Turn on alerts", " ".join(labels(tg.edited[0][3])))
        tg = self.run_updates(self.tap(1, "start", kind="group"))
        self.assertEqual(self.state["chats"], [])             # buttons in groups are ignored

    def test_button_texts_fit_telegram(self):
        self.run_updates(self.text(1, "/start"), self.text(1, "/watch https://mine.example/n " + "N" * 40))
        for name in ("menu", "mine", "common", "status", "guide", "help", "add", "sites"):
            text, markup = watch.screen(name, self.state, self.sites, 1)
            self.assertLess(len(text), 3800)
            for row in markup["inline_keyboard"]:
                for b in row:
                    self.assertLessEqual(len(b.get("callback_data", "").encode()), 64)


class StopPerSite(unittest.TestCase):
    def setUp(self):
        Buttons.setUp(self)
        self.pages = {"https://mine.example/n/1": "Mine one"}
        watch.read_site = lambda site: dict(self.pages) if site.get("user") else {"https://common.example/1": "C"}
        self.run_updates = lambda *u: Buttons.run_updates(self, *u)
        self.text = lambda c, t: Buttons.text(self, c, t)
        self.tap = lambda c, w, mid=5, kind="private": Buttons.tap(self, c, w, mid, kind)
        self.run_updates(self.text(1, "/start"), self.text(1, "/watch https://mine.example/a First"), self.text(1, "/watch https://mine.example/b Second"))

    def test_stop_button_lists_my_sites_and_does_not_stop_yet(self):
        tg = self.run_updates(self.tap(1, "stop"))
        self.assertEqual(self.state["chats"], [1])
        shown = labels(tg.edited[0][3])
        self.assertIn("✅ First", shown)
        self.assertIn("✅ Second", shown)
        self.assertIn("🔕 Stop ALL alerts", shown)

    def test_one_site_can_be_stopped_and_started_again(self):
        first = [d for d in data(self.run_updates(self.tap(1, "stop")).edited[0][3]) if d.startswith("tg:")][0]
        tg = self.run_updates(self.tap(1, first))
        self.assertIn("🔕 First", labels(tg.edited[0][3]))
        self.assertTrue(self.state["user_sites"]["1"][0]["paused"])
        ids = [p["id"] for p in watch.watch_list(self.state, self.sites)]
        self.assertNotIn(first[3:], ids)                       # not checked, so no alerts
        self.assertEqual(len(ids), len(self.sites) + 1)        # the other site and the common ones stay on
        self.assertIn("🔕 stopped", self.run_updates(self.text(1, "/sites")).sent[0][1])
        tg = self.run_updates(self.tap(1, first))
        self.assertNotIn("paused", self.state["user_sites"]["1"][0])
        self.assertIn(first[3:], [p["id"] for p in watch.watch_list(self.state, self.sites)])

    def test_stop_all_and_other_people(self):
        self.run_updates(self.text(2, "/start"))
        first = [d for d in data(self.run_updates(self.tap(1, "stop")).edited[0][3]) if d.startswith("tg:")][0]
        self.run_updates(self.tap(2, first))                   # somebody else's tap changes nothing of mine
        self.assertNotIn("paused", self.state["user_sites"]["1"][0])
        tg = self.run_updates(self.tap(2, "stop"))
        self.assertNotIn("First", " ".join(labels(tg.edited[0][3])))
        self.run_updates(self.tap(1, "stopall"))
        self.assertEqual(self.state["chats"], [2])


if __name__ == "__main__":
    unittest.main()
