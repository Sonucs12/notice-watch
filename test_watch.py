import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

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
    def __init__(self, blocked=()):
        self.sent, self.blocked = [], set(blocked)

    def send(self, chat, text, markup=None):
        self.sent.append((chat, text))
        return chat not in self.blocked


class FakeRedis:
    """The few Redis commands the checker uses, in memory."""

    def __init__(self):
        self.d = {}

    def cmd(self, *a):
        c, k, *r = [str(x) if i else str(x).upper() for i, x in enumerate(a)]
        d = self.d
        if c == "GET":
            return d.get(k)
        if c == "SET":
            d[k] = r[0]
            return "OK"
        if c == "INCR":
            d[k] = str(int(d.get(k, 0)) + 1)
            return int(d[k])
        if c == "HSET":
            h = d.setdefault(k, {})
            for i in range(0, len(r), 2):
                h[r[i]] = r[i + 1]
            return 1
        if c == "HGET":
            return d.get(k, {}).get(r[0])
        if c == "HDEL":
            for f in r:
                d.get(k, {}).pop(f, None)
            return 1
        if c == "HINCRBY":
            h = d.setdefault(k, {})
            h[r[0]] = str(int(h.get(r[0], 0)) + int(r[1]))
            return 1
        if c == "HGETALL":
            return [x for kv in d.get(k, {}).items() for x in kv]
        if c == "SADD":
            d.setdefault(k, set()).add(r[0])
            return 1
        if c == "SMEMBERS":
            return list(d.get(k, set()))
        if c == "LPUSH":
            d.setdefault(k, []).insert(0, r[0])
            return 1
        if c == "LTRIM":
            d[k] = d.get(k, [])[: int(r[1]) + 1]
            return "OK"
        raise AssertionError("fake redis: " + c)

    def pipe(self, cmds):
        return [self.cmd(*c) for c in cmds]


def add_user(r, chat, on=True):
    r.cmd("HSET", "nw:users", chat, json.dumps({"on": on, "first": 1, "last": 1}))
    r.cmd("INCR", "nw:rev")


def add_page(r, chat, sid, url, name, pending=False, paused=False):
    r.cmd("HSET", "nw:pages", sid, json.dumps({"id": sid, "url": url, "name": name, "pending": pending, "added": 1}))
    r.cmd("SADD", f"nw:owners:{sid}", chat)
    mine = {"name": name, "added": 1}
    if paused:
        mine["paused"] = True
    r.cmd("HSET", f"nw:my:{chat}", sid, json.dumps(mine))
    r.cmd("INCR", "nw:rev")


def health(r, sid):
    return json.loads(r.d["nw:health"][sid])


def events(r):
    return [json.loads(x)["type"] for x in r.d.get("nw:log", [])]

class Links(unittest.TestCase):
    def test_extract(self):
        links = watch.extract_links(PAGE, "https://site.example/")
        self.assertEqual(list(links), [
            "https://site.example/notice/1.pdf",
            "https://other.example/n2",
            "https://site.example/doc.pdf",
        ])
        self.assertEqual(links["https://other.example/n2"], "Trials for Khelo India")

    def test_skips_script_text(self):
        self.assertNotIn("https://site.example/no", watch.extract_links(PAGE, "https://site.example/"))

    def test_reads_the_pdf_inside_an_embedpress_viewer(self):
        page = """
        <iframe src="/wp-admin/admin-ajax.php?action=get_viewer&amp;file=https%3A%2F%2Fsite.example%2Fuploads%2FCalendar-2027.pdf&amp;scrolling=0" data-embed-type="PDF"></iframe>
        <iframe src="/image.png"></iframe>
        """
        self.assertEqual(watch.extract_links(page, "https://site.example/events/"), {
            "https://site.example/uploads/Calendar-2027.pdf": "Calendar 2027",
        })



class Flow(unittest.TestCase):
    def setUp(self):
        self.r, self.tg = FakeRedis(), FakeTelegram()
        self.pages = {"a": {"https://s/1": "First notice", "https://s/2": "Second notice"}}
        self.sites = [{"id": "a", "name": "Site <A>", "url": "https://s/"}]
        watch.read_site = lambda site: dict(self.pages[site["id"]])
        add_user(self.r, 1)
        add_user(self.r, 2, on=False)
        self.w = watch.Worker(self.r, self.tg, self.sites, "run1")

    def test_baseline_then_new(self):
        self.assertEqual(self.w.cycle(), 0)
        self.assertEqual(self.tg.sent, [])
        self.pages["a"]["https://s/3"] = "Third <notice>"
        self.assertEqual(self.w.cycle(), 1)
        chat, text = self.tg.sent[0]
        self.assertEqual(chat, 1)                      # person 2 has alerts off
        self.assertIn("Site &lt;A&gt;", text)
        self.assertIn("Third &lt;notice&gt;", text)
        self.assertEqual(self.w.cycle(), 0)            # not repeated
        self.assertEqual(len(json.loads(self.r.d["nw:seen:a"])), 3)
        self.assertEqual(health(self.r, "a")["status"], "ok")
        self.assertIn("alert", events(self.r))
        self.assertEqual(self.r.d["nw:stats"]["alerts_total"], "1")

    def test_writes_worker_state_and_common_pages(self):
        self.w.cycle()
        self.assertEqual(self.r.d["nw:worker"]["phase"], "idle")
        self.assertTrue(int(self.r.d["nw:worker"]["last_check"]) > 0)
        self.assertEqual(json.loads(self.r.d["nw:common"])[0]["id"], "a")

    def test_state_survives_a_restart(self):
        self.w.cycle()
        self.pages["a"]["https://s/3"] = "Third"
        again = watch.Worker(self.r, self.tg, self.sites, "run2")
        self.assertEqual(again.cycle(), 1)

    def test_alert_shows_new_then_six_earlier_then_the_page(self):
        self.w.cycle()
        for i in range(8):
            self.pages["a"][f"https://s/old{i}"] = f"Old {i}"
        self.w.cycle()                                  # these 8 were new at that time
        self.tg.sent.clear()
        fresh = {"https://s/n1": "Fresh one", "https://s/n2": "Fresh two"}
        self.pages["a"] = {**fresh, **self.pages["a"]}  # newest first, like a real notice page
        self.w.cycle()
        text = self.tg.sent[0][1]
        self.assertIn("2 new notices published", text)
        self.assertLess(text.index("Fresh one"), text.index("Fresh two"))
        self.assertLess(text.index("Fresh two"), text.index("Earlier notices"))
        self.assertLess(text.index("Earlier notices"), text.index("Found on page"))
        earlier = text[text.index("Earlier notices"):]
        self.assertEqual(earlier.count("▫️"), 6)
        self.assertNotIn("Fresh", earlier)
        self.assertIn("</a>\n\n👉", text)               # a gap between notices

    def test_only_five_new_are_listed(self):
        text = watch.notice_text({"name": "S", "url": "https://s/"}, [(f"https://s/{i}", f"N{i}") for i in range(8)], [])
        self.assertEqual(text.count("👉"), 5)
        self.assertIn("3 more new on the page", text)
        self.assertNotIn("Earlier notices", text)

    def test_layout_change_is_one_message(self):
        self.w.cycle()
        for i in range(watch.SUSPICIOUS + 1):
            self.pages["a"][f"https://s/n{i}"] = f"N{i}"
        self.assertEqual(self.w.cycle(), 1)
        self.assertIn("layout", self.tg.sent[0][1])

    def test_failure_alert_once_and_status(self):
        self.w.cycle()
        def boom(site):
            raise urllib.error.HTTPError("https://s/", 403, "Forbidden", {}, None)
        watch.read_site = boom
        for _ in range(watch.FAIL_ALERT + 3):
            self.w.cycle()
        warnings = [t for c, t in self.tg.sent if "cannot read" in t]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(health(self.r, "a")["status"], "blocked")
        self.assertEqual(health(self.r, "a")["http"], 403)
        watch.read_site = lambda site: dict(self.pages["a"])
        self.w.cycle()
        self.assertEqual(health(self.r, "a")["status"], "ok")
        self.assertEqual(health(self.r, "a")["fails"], 0)
        self.assertIn("recovered", events(self.r))
        self.assertIn("down", events(self.r))

    def test_an_empty_upload_feed_is_not_an_error(self):
        sites = [{"id": "m", "name": "Media", "url": "https://s/feed", "kind": "wp-media"}]
        watch.read_site = lambda site: {}
        w = watch.Worker(self.r, self.tg, sites, "r")
        w.cycle()
        self.assertEqual(health(self.r, "m")["status"], "ok")
        watch.read_site = lambda site: {"https://s/a.pdf": "New circular"}
        w.cycle()
        self.assertIn("New circular", self.tg.sent[-1][1])

    def test_year_in_the_address_is_filled_in_and_published(self):
        sites = [{"id": "c", "name": "Circulars", "url": "https://s/circular-{year}/", "optional": True}]
        watch.read_site = lambda site: {"https://s/x": "Old"}
        w = watch.Worker(self.r, self.tg, sites, "r")
        w.cycle()
        year = watch.india_day()[:4]
        self.assertEqual(health(self.r, "c")["url"], f"https://s/circular-{year}/")
        self.assertEqual(json.loads(self.r.d["nw:common"])[0]["url"], f"https://s/circular-{year}/")

    def test_optional_page_that_does_not_exist_yet_is_not_a_failure(self):
        sites = [{"id": "c", "name": "Circulars", "url": "https://s/circular-{year}/", "optional": True}]
        def missing(site):
            raise urllib.error.HTTPError(site["url"], 404, "Not Found", {}, None)
        watch.read_site = missing
        w = watch.Worker(self.r, self.tg, sites, "r")
        for _ in range(watch.FAIL_ALERT + 2):
            w.cycle()
        self.assertEqual(health(self.r, "c")["status"], "pending")
        self.assertEqual(health(self.r, "c")["fails"], 0)
        self.assertEqual([t for c, t in self.tg.sent if "cannot read" in t], [])

    def test_watch_list_keeps_the_page_kind(self):
        sites = [{"id": "m", "name": "Media", "url": "https://s/feed", "kind": "wp-media"}]
        config = watch.Config(self.r)
        config.refresh()
        self.assertEqual(watch.watch_list(config, sites)[0]["kind"], "wp-media")

    def test_existing_private_copy_receives_only_the_common_alert(self):
        self.sites[0]["url"] = "https://s.example/news/"
        add_page(self.r, 1, "private-news", "https://www.s.example/news", "My news")
        self.assertEqual(self.w.cycle(), 0)
        self.pages["a"]["https://s.example/calendar.pdf"] = "Calendar"
        self.assertEqual(self.w.cycle(), 1)
        self.assertIn("Calendar", self.tg.sent[0][1])
        self.assertIn("private-news", self.r.d["nw:pages"])

    def test_media_feed_skips_pictures(self):
        watch.read_site = REAL_READ_SITE
        watch.fetch = lambda url, **kw: json.dumps([{"source_url": "https://s/c.jpg", "title": {"rendered": "Cover"}}, {"source_url": "https://s/n.pdf", "title": {"rendered": "Notice"}}])
        found = watch.read_site({"id": "m", "name": "M", "url": "https://s/feed", "kind": "wp-media"})
        self.assertEqual(list(found), ["https://s/n.pdf"])

    def test_other_errors_are_errors_not_blocks(self):
        def boom(site):
            raise OSError("timed out")
        watch.read_site = boom
        self.w.cycle()
        self.assertEqual(health(self.r, "a")["status"], "error")

    def test_person_who_blocked_the_bot_is_turned_off(self):
        self.tg.blocked = {1}
        self.w.cycle()
        self.pages["a"]["https://s/3"] = "Third"
        self.w.cycle()
        self.assertFalse(json.loads(self.r.d["nw:users"]["1"])["on"])
        self.assertIn("blocked_bot", events(self.r))

    def test_config_reloads_only_when_rev_changes(self):
        self.w.cycle()
        calls = []
        original = self.r.pipe
        self.r.pipe = lambda cmds: (calls.append(cmds) or original(cmds))
        self.w.cycle()
        self.assertFalse(any(cmd[0] == "SMEMBERS" for c in calls for cmd in c))
        add_user(self.r, 3)
        self.assertTrue(self.w.config.refresh())

    def test_serve_checks_repeatedly_until_the_time_is_up(self):
        now = [0.0]
        count = []
        self.w.cycle = lambda: (count.append(now[0]) or 0)
        def sleep(s):
            now[0] += s
        watch.serve(self.w, 330, 60, clock=lambda: now[0], sleep=sleep)
        self.assertEqual(count, [0.0, 60.0, 120.0, 180.0, 240.0, 300.0])

    def test_one_redis_failure_does_not_stop_the_run(self):
        calls = []
        def cycle():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("redis not reachable")
            return 0
        self.w.cycle = cycle
        now = [0.0]
        watch.serve(self.w, 200, 60, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        self.assertGreater(len(calls), 1)


class PeoplePages(unittest.TestCase):
    def setUp(self):
        self.r, self.tg = FakeRedis(), FakeTelegram()
        self.seen = {"https://u/1": "Old"}
        watch.read_site = lambda site: dict(self.seen)
        for chat in (1, 2, 3):
            add_user(self.r, chat)
        add_page(self.r, 1, "uabc", "https://u/", "My district")
        self.w = watch.Worker(self.r, self.tg, [], "r")
        self.w.cycle()

    def test_alert_goes_only_to_the_owner_under_their_own_name(self):
        self.seen["https://u/2"] = "New circular"
        self.w.cycle()
        self.assertEqual([c for c, _ in self.tg.sent], [1])
        self.assertIn("My district", self.tg.sent[0][1])

    def test_two_owners_each_see_their_own_name(self):
        self.r.cmd("SADD", "nw:owners:uabc", 2)
        self.r.cmd("HSET", "nw:my:2", "uabc", json.dumps({"name": "Second name", "added": 2}))
        self.r.cmd("INCR", "nw:rev")
        self.seen["https://u/2"] = "New circular"
        self.w.cycle()
        texts = dict(self.tg.sent)
        self.assertIn("My district", texts[1])
        self.assertIn("Second name", texts[2])
        self.assertNotIn(3, texts)
        self.assertEqual(health(self.r, "uabc")["watchers"], 2)

    def test_paused_and_stopped_people_get_nothing(self):
        self.r.cmd("HSET", "nw:my:1", "uabc", json.dumps({"name": "My district", "paused": True, "added": 1}))
        self.r.cmd("INCR", "nw:rev")
        self.seen["https://u/2"] = "New circular"
        self.w.cycle()
        self.assertEqual(self.tg.sent, [])
        self.assertNotIn("uabc", [i["id"] for i in json.loads(self.r.d["nw:worker"]["checking"] or "[]")])

    def test_page_with_no_owner_left_is_dropped_from_health(self):
        self.r.d["nw:pages"].pop("uabc")
        self.r.cmd("INCR", "nw:rev")
        self.w.cycle()
        self.assertNotIn("uabc", self.r.d["nw:health"])

    def test_pending_page_says_it_works_once(self):
        add_page(self.r, 2, "upend", "https://p/", "Pending page", pending=True)
        self.seen = {"https://u/1": "Old"}
        self.w.cycle()
        self.assertIn("Now watching", self.tg.sent[-1][1])
        self.assertFalse(json.loads(self.r.d["nw:pages"]["upend"])["pending"])
        count = len(self.tg.sent)
        self.w.cycle()
        self.assertEqual(len(self.tg.sent), count)

    def test_pending_page_that_never_opens_is_told_after_three_tries(self):
        add_page(self.r, 2, "upend", "https://p/", "Pending page", pending=True)
        def read(site):
            if site["id"] == "upend":
                raise urllib.error.HTTPError(site["url"], 403, "no", {}, None)
            return dict(self.seen)
        watch.read_site = read
        for _ in range(6):
            self.w.cycle()
        told = [t for c, t in self.tg.sent if "could not read" in t]
        self.assertEqual(len(told), 1)


class OldData(unittest.TestCase):
    def test_import_copies_people_pages_and_seen_once(self):
        r = FakeRedis()
        old = {"chats": [5], "seen": {"a": ["https://s/1"], "uzz": ["https://z/1"]},
               "user_sites": {"5": [{"id": "uzz", "name": "Mine", "url": "https://z/", "paused": True}]}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps(old))
            self.assertTrue(watch.import_old_state(r, path))
            self.assertFalse(watch.import_old_state(r, path))     # only once
        self.assertTrue(json.loads(r.d["nw:users"]["5"])["on"])
        self.assertEqual(json.loads(r.d["nw:seen:uzz"]), ["https://z/1"])
        self.assertTrue(json.loads(r.d["nw:my:5"]["uzz"])["paused"])
        self.assertIn("5", r.d["nw:owners:uzz"])
        self.assertIn("import", events(r))

    def test_no_old_file_is_fine(self):
        r = FakeRedis()
        self.assertFalse(watch.import_old_state(r, Path("/nonexistent/state.json")))
        self.assertEqual(r.d["nw:imported"], "1")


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
        r, tg = FakeRedis(), FakeTelegram()
        add_user(r, 1)
        sites = [{"id": "j", "name": "J", "url": "https://js.example/", "js": True}]
        watch.read_site = REAL_READ_SITE
        w = watch.Worker(r, tg, sites, "r")
        w.cycle()
        self.assertEqual(health(r, "j")["status"], "js")
        self.assertEqual(health(r, "j")["fails"], 0)
        self.assertEqual(tg.sent, [])


class NoticeText(unittest.TestCase):
    def test_shows_the_page_it_was_found_on(self):
        text = watch.notice_text({"name": "AFI", "url": "https://www.indianathletics.in/circulars/"}, [("https://x.example/a.pdf", "Entry <1>")])
        self.assertIn('href="https://www.indianathletics.in/circulars/"', text)
        self.assertIn("indianathletics.in/circulars", text)
        self.assertIn("Entry &lt;1&gt;", text)
        self.assertLess(text.index("a.pdf"), text.index("Found on page"))
        self.assertIn("👉", text)
        self.assertIn("1 new notice published", text)
        self.assertIn("</b>\n\n", text)           # a gap after the heading

    def test_feed_pages_show_their_readable_page(self):
        text = watch.notice_text({"name": "F", "url": "https://s.example/wp-json/x?a=1", "view": "https://s.example/"}, [("https://s.example/f.pdf", "F")])
        self.assertNotIn("wp-json", text)
        self.assertIn("s.example", text)

    def test_social_share_and_menu_links_are_not_notices(self):
        html = """<a href="https://www.instagram.com/afi">Instagram</a><a href="https://twitter.com/intent/tweet?u=1">Share on Twitter (opens in a new tab)</a>
        <a href="/about">ABOUT AFI</a><a href="/w">Welcome Address</a><a href="https://x.com/afi/1">#HappyNewYear</a><a href="/gallery">Photo</a>
        <a href="/n/1">AFI circular: Inter-University Championships 2026-27</a><a href="/f.pdf">Entry form</a>"""
        found = watch.extract_links(html, "https://s.example/")
        self.assertEqual(list(found), ["https://s.example/n/1", "https://s.example/f.pdf"])

    def test_pictures_are_not_notices(self):
        found = watch.extract_links('<a href="/a/cover.jpg">Cover picture</a><a href="/n.pdf">Notice</a><a href="/x.PNG?v=1">Banner image</a>', "https://s.example/")
        self.assertEqual(list(found), ["https://s.example/n.pdf"])

    def test_long_page_address_is_shortened(self):
        self.assertLessEqual(len(watch.page_label("https://a.example/" + "x" * 200)), 55)



if __name__ == "__main__":
    unittest.main()
