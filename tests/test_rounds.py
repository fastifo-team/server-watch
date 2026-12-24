"""What the watch concludes from the answers, and who it tells."""
import io
import smtplib
import socketserver
import threading
import unittest
from contextlib import redirect_stderr
from datetime import date, datetime, timezone
from unittest import mock
from zoneinfo import ZoneInfo

import alerts
import history
import probes
import rounds
import settings
import store
from i18n import Language
from probes import DOWN, UP, WARN, Result
from store import Incident
from texts import TEXTS
from words import Words

START = int(datetime(2026, 11, 3, 9, 0, tzinfo=timezone.utc).timestamp())


class Case(unittest.TestCase):
    """Three services whose answers are chosen, and a clock that moves one minute per round."""

    more = {}

    def setUp(self):
        self.settings = settings.read({
            "watch": {"timezone": "UTC", "page": "https://status.orvane.example/", **self.more},
            "service": {
                "site": {"name": {"en": "Website", "fr": "Site"}, "check": "http", "url": "https://www.orvane.example/"},
                "mail": {"name": "Mail", "check": "port", "host": "mail.orvane.example", "port": 587, "help": "Call the host."},
                "disk": {"name": "Disk", "check": "disk", "path": "/srv"},
            },
        })
        self.conn = store.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.now, self.answers, self.connected = START, {}, True

    def round(self, **answers):
        """Change some answers, let a minute pass, and return what deserved a message."""
        self.answers.update(answers)
        self.now += 60

        def look(service, now, before):
            answer = self.answers.get(service.id, UP)
            if isinstance(answer, Exception):
                raise answer
            return answer if isinstance(answer, Result) else Result(answer, "disk.unknown")

        self.changes = rounds.play(self.conn, self.settings, self.now, look, lambda address: self.connected)
        return [(c.kind, c.service.id) for c in self.changes]

    def rounds(self, count, **answers):
        return [change for _ in range(count) for change in self.round(**answers)]

    def message(self, code="en"):
        return alerts.compose(Words(Language(TEXTS, code), self.now, self.settings.zone), self.changes, self.settings.page)


class Rounds(Case):
    def test_one_failure_disturbs_nobody(self):
        self.assertEqual(self.round(site=DOWN) + self.round(site=UP) + self.round(site=DOWN) + self.round(site=UP), [])
        self.assertEqual(store.incidents(self.conn), [])

    def test_an_incident_begins_at_the_first_failure_and_ends_at_the_first_good_answer(self):
        self.assertEqual(self.round(site=UP), [])
        self.assertEqual(self.round(site=DOWN), [])
        self.assertEqual(self.round(), [("new", "site")])
        self.assertEqual(self.rounds(5), [])
        self.assertEqual(self.round(site=UP), [])
        self.assertEqual(self.round(), [("over", "site")])
        incident, = store.incidents(self.conn)
        self.assertEqual((incident.started, incident.ended), (START + 120, START + 540))
        self.assertIn("after 7 minutes", self.message()[1])

    def test_a_breakdown_may_change_nature(self):
        self.rounds(2, site=DOWN)
        self.assertEqual(self.rounds(2, site=WARN), [("new", "site")])
        self.assertEqual(self.rounds(2, site=UP), [("over", "site")])
        self.assertEqual([i.level for i in store.incidents(self.conn)], [WARN, DOWN])

    def test_answers_that_go_back_and_forth_are_a_breakdown_too(self):
        self.assertEqual(self.round(site=WARN) + self.round(site=DOWN), [("new", "site")])
        self.assertEqual(store.incidents(self.conn)[0].started, START + 60)

    def test_everything_that_breaks_at_once_makes_one_message(self):
        self.rounds(1, site=DOWN, mail=DOWN, disk=DOWN)
        self.assertEqual(len(self.round()), 3)
        self.assertEqual(self.message()[0], "Alert: Website and 2 others")
        self.assertEqual(self.message("fr")[0], "Alerte\xa0: Site et 2 autres")

    def test_when_the_watch_is_cut_off_it_accuses_nobody(self):
        self.settings = settings.Settings(self.settings.services, zone=self.settings.zone, reference="192.0.2.1:53")
        self.connected = False
        self.assertEqual(self.rounds(3, site=DOWN, mail=DOWN, disk=DOWN), [("new", "disk")], "a disk needs no network")
        self.assertEqual(store.fact(self.conn, "blind_since"), START + 60)
        self.connected = True
        self.assertEqual(self.rounds(3), [("new", "site"), ("new", "mail")])
        self.assertIsNone(store.fact(self.conn, "blind_since"))

    def test_a_breakdown_that_lasts_is_told_again_once_a_day(self):
        self.rounds(2, site=DOWN, mail=WARN)
        self.now += 23 * 3600
        self.assertEqual(self.round(), [])
        self.now += 3600
        self.assertEqual(self.round(), [("still", "site")], "what is only to watch is not repeated")
        self.assertEqual(self.message()[0], "Still down: Website")
        self.assertIn("Still to be repaired, since yesterday, 09:01.", self.message()[1])
        self.assertEqual(self.round(), [])

    def test_a_check_that_crashes_is_reported_and_stops_nothing(self):
        def broken(path):
            raise ZeroDivisionError("oops")

        with mock.patch.dict(probes.CHECKS, disk=broken):
            result = rounds.look(self.settings.services[2], START, None)
        self.assertEqual((result.state, result.values), (DOWN, {"reason": "ZeroDivisionError: oops"}))

    def test_each_check_receives_what_it_asks_for(self):
        with mock.patch.dict(probes.CHECKS, disk=lambda path, *, now, before: Result(UP, "x", {"n": now, "path": path})):
            self.assertEqual(rounds.look(self.settings.services[2], 12, None).values, {"n": 12, "path": "/srv"})

    def test_a_round_that_fails_half_way_leaves_nothing_behind(self):
        self.rounds(1, site=DOWN)
        with mock.patch("store.set_fact", side_effect=[None, RuntimeError]), self.assertRaises(RuntimeError):
            self.round()
        self.assertEqual(store.incidents(self.conn), [])
        self.assertEqual(self.round(), [("new", "site")])


class Messages(Case):
    def test_a_message_says_what_where_since_when_and_what_to_do(self):
        self.rounds(2, mail=Result(DOWN, "net.refused"))
        subject, body = self.message()
        self.assertEqual(subject, "Alert: Mail")
        self.assertEqual(body, (
            "No server answers any more.\nNoticed today at 09:01.\nWhat to do first: Call the host.\nmail.orvane.example:587\n\n"
            "Status page: https://status.orvane.example/\n"
        ))
        self.rounds(2, mail=UP)
        self.assertEqual(self.message()[0], "Fixed: Mail")
        self.assertNotIn("What to do", self.message()[1])
        self.rounds(2, mail=WARN)
        self.assertEqual(self.message("fr")[0], "À surveiller\xa0: Mail")

    def test_a_message_that_cannot_leave_waits_and_the_other_channel_speaks(self):
        said, mail = [], mock.Mock(side_effect=[OSError("no network"), OSError("no network"), None, None])
        ways = {"email": mail, "webhook": lambda subject, body: said.append(subject)}
        for name in ways:
            store.queue(self.conn, name, "Alert: Mail", "…", START)
            store.queue(self.conn, name, "Alert: Disk", "…", START)
        with redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(alerts.deliver(self.conn, ways, START), 2)
            self.assertEqual(said, ["Alert: Mail", "Alert: Disk"])
            self.assertEqual(mail.call_count, 1, "a broken channel is tried once per round")
            self.assertEqual(alerts.deliver(self.conn, ways, START + 60), 2)
        self.assertIn("email: OSError: no network", errors.getvalue())
        self.assertEqual(alerts.deliver(self.conn, ways, START + 120), 0)
        self.assertEqual((mail.call_args.args[0], len(said)), ("Alert: Disk", 2))

    @mock.patch("socket.getfqdn", side_effect=AssertionError("this question can take half a minute"))
    def test_an_email_really_goes_through_a_mail_server(self, _):
        received = []

        class Smtp(socketserver.StreamRequestHandler):
            def handle(self):
                self.wfile.write(b"220 ready\r\n")
                while line := self.rfile.readline().decode().strip():
                    received.append(line)
                    if line.upper() == "DATA":
                        self.wfile.write(b"354 go on\r\n")
                        while (line := self.rfile.readline().decode().strip()) != ".":
                            received.append(line)
                    self.wfile.write(b"221 bye\r\n" if line.upper() == "QUIT" else b"250 ok\r\n")

        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Smtp) as server:
            server.daemon_threads = True  # a failure here must not wait for the other side
            threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
            options = {"host": "127.0.0.1", "port": server.server_address[1], "from": "watch@orvane.example",
                       "to": ["a@orvane.example", "b@orvane.example"]}
            alerts.send_email({**options, "tls": False}, "Alerte\xa0: Site", "La page donne une erreur 500.\n")
            text = "\n".join(received)
            self.assertIn("rcpt TO:<b@orvane.example>".lower(), text.lower())
            self.assertIn("La page donne une erreur 500.", text)
            self.assertIn("To: a@orvane.example, b@orvane.example", text)
            received.clear()
            with self.assertRaises(smtplib.SMTPNotSupportedError):  # no encryption offered: nothing is said
                alerts.send_email(options, "x", "y")
            server.shutdown()
        self.assertNotIn("mail from", "\n".join(received).lower())


def incident(start, end, level=DOWN):
    return Incident(1, "site", level, Result(level, "x"), start, end, start)


class History(unittest.TestCase):
    zone = ZoneInfo("Europe/Paris")

    def at(self, *when):
        return int(datetime(*when, tzinfo=self.zone).timestamp())

    def test_an_interruption_across_midnight_belongs_to_both_days(self):
        past = [incident(self.at(2026, 11, 3, 23, 50), self.at(2026, 11, 4, 0, 25))]
        days = history.days(past, 0, self.at(2026, 11, 5, 12, 0), 4, self.zone)
        self.assertEqual([(d.day, level, seconds) for d, level, seconds in days], [(2, "", 0), (3, DOWN, 600), (4, DOWN, 1500), (5, "", 0)])

    def test_the_worst_of_the_day_is_kept(self):
        past = [incident(self.at(2026, 11, 3, 8, 0), self.at(2026, 11, 3, 20, 0), WARN),
                incident(self.at(2026, 11, 3, 21, 0), self.at(2026, 11, 3, 21, 5))]
        self.assertEqual(history.days(past, 0, self.at(2026, 11, 3, 23, 0), 1, self.zone)[0][1:], (DOWN, 300))

    def test_an_incident_still_open_counts_until_now(self):
        now = self.at(2026, 11, 3, 9, 30)
        self.assertEqual(history.days([incident(now - 900, None)], 0, now, 1, self.zone)[0][1:], (DOWN, 900))

    def test_what_has_just_begun_shows_at_once(self):
        now = self.at(2026, 11, 3, 9, 30)
        past = [incident(now - 7200, now, WARN), incident(now, None)]
        self.assertEqual([day[1:] for day in history.days(past, 0, now, 2, self.zone)], [("", 0), (DOWN, 0)])

    def test_days_before_the_watch_began_are_not_called_good(self):
        now, first = self.at(2026, 11, 3, 9, 30), self.at(2026, 11, 2, 15, 0)
        self.assertEqual([level for _, level, _ in history.days([], first, now, 3, self.zone)], ["none", "", ""])

    def test_the_day_the_clocks_change_lasts_25_hours(self):
        start, end = history.midnight(date(2026, 10, 25), self.zone), history.midnight(date(2026, 10, 26), self.zone)
        self.assertEqual((end - start) / 3600, 25)
        self.assertEqual(history.available([incident(start, start + 3600)], start, end), 96)

    def test_availability_ignores_what_is_only_to_watch(self):
        self.assertEqual(history.available([incident(0, 500, WARN), incident(500, 501)], 0, 1000), 99.9)
        self.assertEqual(history.available([], 5, 5), 100)

    def test_the_bounds_of_a_month(self):
        start, end = history.month_bounds("2026-12", self.zone)
        self.assertEqual((start, end), (self.at(2026, 12, 1), self.at(2027, 1, 1)))

    def test_when_the_disk_will_be_full(self):
        today = date(2026, 11, 30)
        steady = [(f"2026-11-{day:02}", 60 + day * 0.5) for day in range(1, 31)]
        self.assertEqual(history.full_on(steady, today), date(2027, 1, 19))
        odd = [(day, value + 20 if day == "2026-11-15" else value) for day, value in steady]
        self.assertLess(abs((history.full_on(odd, today) - date(2027, 1, 19)).days), 3, "one odd day changes little")
        self.assertIsNone(history.full_on(steady[:5], today), "too few days to say anything")
        self.assertIsNone(history.full_on([(day, 80 - i) for i, (day, _) in enumerate(steady)], today), "it empties")
        self.assertIsNone(history.full_on([(day, 60 + i / 100) for i, (day, _) in enumerate(steady)], today), "in ten years")


if __name__ == "__main__":
    unittest.main()
