"""The demonstration and the command, from the outside: what a visitor or an administrator would do."""
import io
import json
import os
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import app
import demo
import pages
import probes
import settings
import store
import web
from i18n import Language
from probes import DOWN, UP, Result
from tests.client import Client
from texts import TEXTS
from words import Words

NOW = int(datetime(2026, 12, 23, 10, 40).timestamp())


class Demonstration(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now, self.company = NOW, demo.Company(Path(folder.name), NOW)
        self.addCleanup(self.company.close)
        self.conn = store.connect(":memory:", shared=True)
        self.addCleanup(self.conn.close)
        demo.fill(self.conn, NOW)
        self.visitor = Client(app.make_app(self.company, self.conn, b"x" * 32, lambda: self.now))

    def do(self, action, name):
        self.now += 60
        answer = self.visitor.post(f"/{action}/{name}")
        self.assertEqual((answer.status, answer.location), (303, "/"))
        return self.visitor.get("/").text

    def test_everything_works_at_first(self):
        page = self.visitor.get("/").text
        self.assertIn("<h1>Everything works.</h1>", page)
        for name, *_ in demo.SERVICES.values():
            self.assertIn(f"<h3>{name}</h3>", page)
        self.assertIn("Restored: 12,480 rows found", page)
        self.assertIn("99.90% available", page)
        self.assertIn("89 nights out of 90", page)
        self.assertNotIn("Message sent", page)

    def test_each_service_can_be_broken_and_repaired_for_real(self):
        self.visitor.get("/")
        for name, (title, _, address, help, _) in demo.SERVICES.items():
            with self.subTest(name):
                page = self.do("break", name)
                self.assertRegex(page, r"<h1>One (problem at the moment|thing to watch)\.</h1>")
                self.assertRegex(page, f"<h2>(Alert|To watch): {title}</h2>")
                self.assertIn(address, page)
                self.assertIn(f"What to do first: {web.esc(help)}", page)
                self.assertIn(f'aria-label="Repair: {title}"', page)
                page = self.do("repair", name)
                self.assertIn("<h1>Everything works.</h1>", page)
                self.assertIn(f"<h2>Fixed: {title}</h2>", page)
                self.assertIn("after 1 minute.", page)

    def test_the_message_is_shown_once(self):
        self.visitor.get("/")
        self.assertIn("Message sent today at 10:41", self.do("break", "orders"))
        self.assertNotIn("Message sent", self.visitor.get("/").text)

    def test_breaking_twice_changes_nothing(self):
        self.visitor.get("/")
        self.do("break", "orders")
        self.assertNotIn("Message sent", self.do("break", "orders"))
        self.assertIn("Everything works.", self.do("repair", "orders"))
        self.assertIn("Everything works.", self.do("repair", "orders"))

    def test_only_the_buttons_of_the_page_can_break_something(self):
        self.visitor.get("/")
        self.assertEqual(self.visitor.post("/break/orders", token=False).status, 403)
        self.assertEqual(self.visitor.post("/break/everything").status, 404)
        self.assertEqual(self.visitor.get("/break/orders").status, 405)
        self.assertEqual(self.company.broken, set())

    def test_the_page_looks_again_after_a_while(self):
        self.visitor.get("/")
        self.company.damage("website")
        for _ in range(3):
            self.now += 5
            self.assertIn("Everything works.", self.visitor.get("/").text)
        self.now += 20
        self.visitor.get("/")
        self.now += 20
        self.assertIn("One problem at the moment.", self.visitor.get("/").text)

    def test_the_report_of_a_month(self):
        page = self.visitor.get("/reports/2026-11").text
        self.assertIn("<h1>November 2026</h1>", page)
        self.assertIn("One interruption: 23 minutes.", page)
        felt, caught = page.split("<h2>Caught in time</h2>")
        self.assertIn("Breakdown at the mail provider.", felt)
        self.assertNotIn("Backup of the orders", felt)
        self.assertIn("The last backup cannot be restored.", caught)
        self.assertIn("99.94% available", page)
        self.assertRegex(page, r"74% full\. At this pace, it will be full around \d+ (April|Apr|May) 2027")
        self.assertIn("2 interruptions, 1 h 59 min in all.", self.visitor.get("/reports/2026-10").text)
        for month in ("2026-12", "2026-01", "2026-13", "x"):
            self.assertEqual(self.visitor.get(f"/reports/{month}").status, 404, month)

    def test_both_languages(self):
        page = self.visitor.get("/?lang=fr").text
        self.assertIn('<html lang="fr">', page)
        self.assertIn("<h1>Tout fonctionne.</h1>", page)
        self.assertIn("Disponible à 99,90 %", page)
        self.assertIn("Alerte\xa0: Commandes en ligne", self.do("break", "orders"))
        self.assertIn("<h1>Novembre 2026</h1>", self.visitor.get("/reports/2026-11").text)

    def test_the_state_as_data(self):
        self.visitor.get("/")
        self.do("break", "orders")
        data = json.loads(self.visitor.get("/status.json").body)
        self.assertEqual(data["state"], DOWN)
        orders = next(s for s in data["services"] if s["id"] == "orders")
        self.assertEqual((orders["state"], orders["found"]), (DOWN, "No server answers any more"))
        self.assertEqual(datetime.fromisoformat(orders["since"]).timestamp(), NOW + 60)
        self.assertEqual((data["incidents"][0]["service"], data["incidents"][0]["ended"]), ("orders", None))


class Command(unittest.TestCase):
    """The real use: a settings file, a round per minute, plain files for a web server."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.now = Path(folder.name), int(datetime(2026, 12, 23, 10, 40, tzinfo=timezone.utc).timestamp())
        self.trace = self.folder / "export"
        self.config = self.folder / "watch.toml"
        self.config.write_text(f"""
[watch]
company = "Dupont & fils"
page = "https://status.dupont.example"
timezone = "UTC"
[tell]
webhook = "https://chat.dupont.example/hook"
[service.export]
name = {{ en = "Nightly <export>", fr = "Envoi de nuit" }}
check = "job"
file = "{self.trace.as_posix()}"
""", "utf-8")
        self.said = []

    def check(self, minutes=1, broken=False):
        self.now += 60 * minutes

        def hook(url, subject, body):
            if broken:
                raise OSError("no network")
            self.said.append((subject, body))

        with mock.patch("alerts.send_webhook", hook), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return app.check(self.config, self.folder / "data", self.folder / "public", self.now)

    def touch(self):
        self.trace.touch()
        os.utime(self.trace, (self.now, self.now))

    def read(self, name):
        return (self.folder / "public" / name).read_text("utf-8")

    def test_a_round_writes_pages_that_stand_alone(self):
        self.touch()
        self.assertEqual(self.check(), 0)
        page = self.read("index.html")
        self.assertEqual(page, self.read("en.html"))
        self.assertIn("Everything works.", page)
        self.assertIn("<h3>Nightly &lt;export&gt;</h3>", page)
        self.assertIn("Dupont &amp; fils", page)
        self.assertIn("Tout fonctionne.", self.read("fr.html"))
        self.assertNotIn("<form", page)
        self.assertNotIn("invented", page)
        for address in re.findall(r'(?:src|href)="([^":]+)"', page):
            self.assertTrue((self.folder / "public" / address).is_file(), address)
        self.assertEqual(json.loads(self.read("status.json"))["services"][0]["state"], UP)

    def test_a_person_who_runs_it_by_hand_reads_the_answers(self):
        def lines():
            return app.answers(self.config, self.folder / "data", self.now)

        self.check()
        self.assertEqual(lines(), ["! Nightly <export>: Has never finished"])
        self.touch()
        self.check()
        self.assertEqual(lines(), ["  Nightly <export>: Finished today at 10:41"])

    def test_people_are_told_and_a_lost_message_is_sent_later(self):
        self.check()
        self.assertEqual(self.check(broken=True), 1)
        self.assertEqual(self.said, [])
        self.assertIn("One problem at the moment.", self.read("index.html"))
        self.assertEqual(self.check(), 0)
        self.assertEqual([subject for subject, _ in self.said], ["Alert: Nightly <export>"])
        self.touch()
        self.check()
        self.check()
        self.assertEqual(self.said[-1][0], "Fixed: Nightly <export>")

    def test_the_report_comes_on_the_first_of_the_month(self):
        self.touch()
        self.check()
        self.assertNotIn("report-", self.read("index.html"), "no report yet, so no link to it")
        self.now = int(datetime.fromisoformat("2027-01-01T00:01:00+00:00").timestamp())
        self.touch()
        self.check()
        self.check()
        self.assertEqual(self.said, [("Your servers: December 2026", "https://status.dupont.example/report-2026-12.en.html\n")])
        self.assertIn("Décembre 2026", self.read("report-2026-12.fr.html"))
        self.assertIn('href="report-2026-12.en.html"', self.read("index.html"))

    def test_a_note_explains_an_incident_and_rewrites_its_report(self):
        self.check()
        self.check()
        self.now = int(datetime.fromisoformat("2027-01-05T10:00:00+00:00").timestamp())
        self.touch()
        self.check()
        self.assertNotIn("password", self.read("report-2026-12.en.html"))
        number = json.loads(self.read("status.json"))["incidents"][0]["number"]
        folders = self.folder / "data", self.folder / "public"
        self.assertTrue(app.note(self.config, *folders, number, " The password had changed. "))
        self.assertFalse(app.note(self.config, *folders, 99, "x"))
        self.check()
        self.assertIn('<p class="note">The password had changed.</p>', self.read("report-2026-12.en.html"))

    def test_a_mistake_in_the_settings_is_explained(self):
        good = 'check = "job"\nfile = "x"\n'
        for content, expected in (
            ("", "nothing to watch"),
            ("[service.a]\ncheck = 'htpp'", "[service.a] “check” should be one of: http"),
            ("[service.a]\ncheck = 'http'", "[service.a] “url” is missing"),
            ("[service.a]\ncheck = 'http'\nurl = 'file:///etc/passwd'", "should start with http"),
            (f"[service.a]\n{good}hour = 3", "“hour” means nothing for a check of type “job”"),
            (f"[service.a]\n{good}now = 3", "“now” means nothing"),
            ("[service.a]\ncheck = 'backup'\nfolder = '/x'\nrestore = 'sqlite'", "“table” is missing"),
            (f"[service.a]\n{good}[watch]\nconfirm = '2'", "“confirm” should be a whole number"),
            (f"[service.a]\n{good}[watch]\nconfirm = 0", "“confirm” should be 1 or more"),
            (f"[service.a]\n{good}[watch]\nlanguage = 'de'", "“language” should be one of: en, fr"),
            (f"[service.a]\n{good}[watch]\ntimezone = 'Paris'", "Europe/Paris"),
            (f"[service.a]\n{good}[watch]\nreference = 'x'", "192.0.2.1:53"),
            (f"[service.a]\n{good}[watch]\nservices = 'x'", "“services” is not a known setting"),
            (f"[service.a]\n{good}[tell.email]\nhost = 'x'\nto = 'x'", "[tell.email] needs “from”"),
            ("[service.a", "watch.toml"),
        ):
            self.config.write_text(content, "utf-8")
            with self.subTest(expected), self.assertRaises(settings.Mistake) as raised:
                settings.load(self.config)
            self.assertIn(expected, str(raised.exception))

    def test_the_example_settings_are_right(self):
        services = settings.load(app.HERE / "watch.toml").services
        self.assertEqual({s.check for s in services}, set(probes.CHECKS))
        self.assertEqual([s.address for s in services][:4], [
            "https://www.orvane.example/", "www.orvane.example:443", "mail.orvane.example:587", "watch@files.orvane.example:/srv"
        ])


class Texts(unittest.TestCase):
    def words(self, code="en"):
        return Words(Language(TEXTS, code), NOW)

    def test_every_answer_has_a_sentence_in_both_languages(self):
        source = Path(probes.__file__).read_text("utf-8") + Path(app.HERE, "rounds.py").read_text("utf-8")
        keys = set(re.findall(r'"((?:http|net|certificate|port|disk|backup|job|command|check)\.[a-z]+)"', source))
        self.assertGreater(len(keys), 25)
        values = {"ms": 12, "seconds": 4.2, "status": 500, "text": "x", "host": "x", "reason": "x", "used": 88, "free": 10**10, "at": NOW}
        for key in keys:
            given = {**values, "n": 3} if "|" in TEXTS[key][0] else values
            for code in ("en", "fr"):
                self.assertNotIn("{", self.words(code).sentence(Result(UP, key, given)), key)

    def test_moments_and_durations(self):
        w, fr = self.words(), self.words("fr")
        self.assertEqual([w.when(NOW - h * 3600) for h in (1, 12, 72)], ["today at 09:40", "yesterday at 22:40", "on 20 Dec at 10:40"])
        self.assertEqual(fr.since(NOW - 72 * 3600), "depuis le 20 déc. à 10:40")
        lasted = [(20, "less than a minute"), (60, "1 minute"), (1500, "25 minutes"), (3600, "1 h"), (6720, "1 h 52 min"),
                  (86400, "1 day"), (260000, "3 days")]
        for seconds, expected in lasted:
            self.assertEqual(w.duration(seconds), expected)
        self.assertEqual([w.size(n).replace("\u00a0", " ") for n in (999, 1500, 38_400_000_000)], ["999 B", "1.5 kB", "38 GB"])

    def test_availability_is_counted_from_the_first_day_of_the_watch(self):
        content = {"service": {"site": {"check": "http", "url": "https://www.orvane.example/"}}}
        conn, answer = store.connect(":memory:"), Result(UP, "http.up", {"ms": 9})
        self.addCleanup(conn.close)
        store.keep(conn, store.Known("site", NOW - 86400, UP, NOW, 0, NOW, answer, NOW))
        store.open_incident(conn, "site", Result(DOWN, "net.refused"), NOW - 7200, NOW, NOW - 3600)
        page = pages.status(self.words(), conn, settings.read(content), pages.FILES)
        self.assertIn("95.83% available", page)
        self.assertEqual(page.count('<li class="none">'), 88)

    def test_availability_is_never_rounded_up(self):
        self.assertEqual([pages.share(self.words(), x) for x in (100, 99.996, 99.9)], ["100", "99.99", "99.90"])


if __name__ == "__main__":
    unittest.main()
