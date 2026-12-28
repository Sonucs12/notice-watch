import unittest
import watch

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

    def send(self, chat, text):
        self.sent.append((chat, text))
        return True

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
        self.assertIn("not yet", tg.sent[0][1])
        watch.check_all(tg, state, self.sites, "d")
        tg.sent.clear()
        tg._updates = [{"update_id": 3, "message": {"chat": {"id": 77}, "text": "/status"}},
                       {"update_id": 4, "message": {"chat": {"id": 80}, "text": "/status"}}]
        watch.handle_commands(tg, state, self.sites)
        self.assertIn("just now", tg.sent[0][1])
        self.assertIn("subscribed", tg.sent[0][1])
        self.assertIn("not subscribed", tg.sent[1][1])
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
        self.assertTrue(any("/stop" in text and "Commands" in text for _, text in tg.sent))
        self.assertEqual(state["offset"], 14)


if __name__ == "__main__":
    unittest.main()
