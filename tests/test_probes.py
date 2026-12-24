"""The checks, against real servers, a real certificate and real files."""
import gzip
import os
import shutil
import socket
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import probes
from probes import DOWN, UP, WARN, Result

NOW = 1_790_000_000
DAY = 86400


class Pages(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/moved":
            self.send_response(302)
            self.send_header("Location", "/")
            return self.end_headers()
        if self.path == "/hangs":
            time.sleep(0.4)
        self.send_response(500 if self.path == "/broken" else 200)
        self.end_headers()
        if self.path == "/drops":
            for _ in range(12):
                time.sleep(0.05)
                self.wfile.write(b".")
        self.wfile.write("<h1>Orvane, à votre service</h1>".encode())

    def log_message(self, *args):
        pass


class Quiet(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Quiet(("127.0.0.1", 0), Pages)
        threading.Thread(target=cls.server.serve_forever, args=(0.02,), daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def found(self, path, **options):
        return probes.http(self.url + path, **options)

    def test_a_page_that_answers(self):
        result = self.found("/", contains="à votre service")
        self.assertEqual((result.state, result.key), (UP, "http.up"))
        self.assertGreaterEqual(result.values["ms"], 1)
        self.assertGreater(result.measure, 0)

    def test_a_redirection_is_followed(self):
        self.assertEqual(self.found("/moved", contains="Orvane").state, UP)

    def test_an_error_page_is_a_breakdown(self):
        self.assertEqual(self.found("/broken"), Result(DOWN, "http.status", {"status": 500}))

    def test_a_page_that_lost_its_content_is_a_breakdown(self):
        self.assertEqual(self.found("/", contains="Basket"), Result(DOWN, "http.text", {"text": "Basket"}))

    def test_a_slow_page_is_only_to_watch(self):
        result = self.found("/hangs", slow=0.2)
        self.assertEqual((result.state, result.key), (WARN, "http.slow"))

    def test_a_silent_server_does_not_hold_the_round(self):
        started = time.monotonic()
        self.assertEqual(self.found("/hangs", timeout=0.1).key, "net.timeout")
        self.assertLess(time.monotonic() - started, 0.35)

    def test_a_page_sent_drop_by_drop_does_not_hold_the_round(self):
        started = time.monotonic()
        self.assertEqual(self.found("/drops", timeout=0.2).key, "net.timeout")
        self.assertLess(time.monotonic() - started, 0.5)

    def test_nobody_answers(self):
        with socket.socket() as busy:  # taken, but not listening
            busy.bind(("127.0.0.1", 0))
            address = busy.getsockname()
            self.assertEqual(probes.http("http://%s:%d/" % address).key, "net.refused")
            self.assertEqual(probes.port(*address).key, "net.refused")
            self.assertFalse(probes.reachable("%s:%d" % address))
        self.assertTrue(probes.reachable(f"127.0.0.1:{self.server.server_port}"))

    def test_a_name_that_no_longer_exists(self):
        with mock.patch("socket.getaddrinfo", side_effect=socket.gaierror(-2, "unknown")):
            self.assertEqual(self.found("/").values, {"host": "127.0.0.1"})
            self.assertEqual(probes.port("mail.orvane.example", 25), Result(DOWN, "net.name", {"host": "mail.orvane.example"}))

    def test_any_other_network_error_is_told(self):
        with mock.patch("socket.create_connection", side_effect=OSError("no route to host")):
            self.assertEqual(probes.port("192.0.2.1", 25), Result(DOWN, "net.error", {"reason": "no route to host"}))


class Greeting(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.sendall(b"220 mail.orvane.example ready\r\n")


class Port(unittest.TestCase):
    def test_a_server_should_say_the_right_thing(self):
        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Greeting) as server:
            threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
            address = server.server_address
            self.assertEqual(probes.port(*address, greeting="220").state, UP)
            self.assertEqual(probes.port(*address).state, UP)
            self.assertEqual(probes.port(*address, greeting="+OK"), Result(DOWN, "port.greeting"))
            server.shutdown()


@unittest.skipUnless(shutil.which("openssl"), "openssl makes the certificate of this test")
class Certificate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.file, key = Path(cls.folder.name, "site.pem"), Path(cls.folder.name, "site.key")
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "30",
             "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost", "-keyout", key, "-out", cls.file],
            check=True, capture_output=True,
        )
        cls.context = probes.ssl.SSLContext(probes.ssl.PROTOCOL_TLS_SERVER)
        cls.context.load_cert_chain(cls.file, key)
        cls.server = Quiet(("127.0.0.1", 0), Pages)
        cls.server.socket = cls.context.wrap_socket(cls.server.socket, server_side=True)
        threading.Thread(target=cls.server.serve_forever, args=(0.02,), daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.folder.cleanup()

    def found(self, host="localhost", days_later=0, **options):
        now = int(time.time()) + days_later * DAY + 3600
        return probes.certificate(host, self.server.server_port, now=now, **options)

    def test_the_days_left_are_counted(self):
        self.assertEqual(self.found(authority=str(self.file)), Result(UP, "certificate.up", {"n": 29}, 29))
        self.assertEqual(self.found(authority=str(self.file), days_later=20), Result(WARN, "certificate.soon", {"n": 9}, 9))

    def test_a_certificate_nobody_vouches_for_is_refused(self):
        result = self.found()
        self.assertEqual((result.state, result.key), (DOWN, "certificate.refused"))
        self.assertIn("self", result.values["reason"])

    def test_a_certificate_for_another_name_is_refused(self):
        self.assertEqual(self.found("127.0.0.1", authority=str(self.file)).key, "certificate.name")

    def test_a_site_whose_certificate_is_refused_is_down(self):
        self.assertEqual(probes.http(f"https://localhost:{self.server.server_port}/").key, "certificate.refused")


class Disk(unittest.TestCase):
    def test_the_two_limits(self):
        for used, state, key in ((84, UP, "disk.up"), (85, WARN, "disk.high"), (94, WARN, "disk.high"), (95, DOWN, "disk.high")):
            with mock.patch("shutil.disk_usage", return_value=(110, used, 100 - used)):  # 10 are kept for the system
                self.assertEqual(probes.disk("/"), Result(state, key, {"used": used, "free": 100 - used}, used))

    def test_the_disk_of_another_server_is_read_through_ssh(self):
        answer = "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/sda 2 9000000 1000000 90% /srv data\n"
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout=answer)) as run:
            result = probes.disk("/srv data", server="files.orvane.example")
        self.assertEqual((result.state, result.values), (WARN, {"used": 90, "free": 1_024_000_000}))
        self.assertEqual(run.call_args.args[0][-5:], ["-o", "ConnectTimeout=8", "--", "files.orvane.example", "df -Pk '/srv data'"])

    def test_a_disk_that_says_nothing_is_a_breakdown(self):
        self.assertEqual(probes.disk("/this/does/not/exist").key, "disk.unknown")
        with mock.patch.object(probes, "SSH", [sys.executable, "-c", "print('?')"]):
            self.assertEqual(probes.disk("/", server="x").key, "disk.unknown")
        with mock.patch.object(probes, "SSH", [sys.executable, "-c", "raise SystemExit(255)"]):
            self.assertEqual(probes.disk("/", server="x").key, "disk.unknown")


class Backup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def make(self, name, rows=200, hours_ago=5.0, keep=1.0, damaged=False):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE customers AS SELECT 'customer' AS name")
        conn.execute("CREATE TABLE orders (number INTEGER, text TEXT)")
        conn.executemany("INSERT INTO orders VALUES (?, ?)", ((n, os.urandom(20).hex()) for n in range(rows)))
        conn.commit()
        content = conn.serialize()
        if damaged:  # the customers are lost, the orders are still there
            page = content.rindex(b"customer") // 4096 * 4096
            content = content[:page] + bytes(4096) + content[page + 4096:]
        content = gzip.compress(content) if name.endswith(".gz") else content
        conn.close()
        (self.folder / name).write_bytes(content[: int(len(content) * keep)])
        os.utime(self.folder / name, (NOW - hours_ago * 3600,) * 2)

    def found(self, before=None, **options):
        options = {"restore": "sqlite", "table": "orders", **options}
        return probes.backup(str(self.folder), now=NOW, before=before, **options)

    def test_the_last_backup_is_restored_and_counted(self):
        self.make("monday.db.gz", rows=180, hours_ago=29)
        self.make("tuesday.db.gz", rows=200)
        self.assertEqual((self.found().key, self.found().values["n"]), ("backup.restored", 200))
        self.make("wednesday.db", rows=210, hours_ago=1)
        self.assertEqual(self.found().values["n"], 210)

    def test_no_backup_and_no_new_backup(self):
        self.assertEqual(self.found().key, "backup.none")
        (self.folder / "a folder").mkdir()
        self.assertEqual(self.found().key, "backup.none")
        self.make("monday.db.gz", hours_ago=27)
        self.assertEqual(self.found(), Result(DOWN, "backup.old", {"at": NOW - 27 * 3600}))

    def test_a_file_cut_short_cannot_be_restored(self):
        self.make("monday.db.gz", keep=0.6)
        self.assertEqual((self.found().state, self.found().key), (DOWN, "backup.unreadable"))
        self.assertEqual(self.found(restore="").key, "backup.up", "without restoring it, nobody would know")

    def test_a_damaged_database_or_a_missing_table_cannot_be_restored(self):
        self.make("monday.db", keep=0.6)
        self.assertEqual(self.found().key, "backup.unreadable")
        self.make("monday.db", damaged=True)
        self.assertEqual(self.found().key, "backup.unreadable")
        self.make("monday.db")
        self.assertEqual(self.found(table="invoices").key, "backup.unreadable")

    def test_a_backup_with_too_few_rows(self):
        self.make("monday.db.gz", rows=3)
        self.assertEqual((self.found(rows=100).state, self.found(rows=100).key), (DOWN, "backup.empty"))

    def test_a_backup_that_shrank_by_half_is_to_watch(self):
        self.make("monday.db.gz", rows=2000, hours_ago=29)
        self.make("tuesday.db.gz", rows=200)
        self.assertEqual((self.found().state, self.found().key), (WARN, "backup.small"))

    def test_each_file_is_restored_only_once(self):
        self.make("monday.db.gz")
        first = self.found()
        with mock.patch("probes._restore_sqlite", side_effect=AssertionError("restored again")):
            self.assertIs(self.found(before=first), first)
        self.make("tuesday.db.gz", rows=201, hours_ago=2)
        self.assertEqual(self.found(before=first).values["n"], 201)

    def test_a_command_can_restore_other_databases(self):
        self.make("monday.dump")
        count = "import os, sys; os.write(1, b'restaur\\xe9\\n%d\\n' % (os.path.getsize(sys.argv[1]) > 0 and 4821))"  # an old program: not UTF-8
        self.assertEqual(self.found(restore=[sys.executable, "-c", count]).values["n"], 4821)
        for command in ([sys.executable, "-c", "raise SystemExit(1)"], [sys.executable, "-c", ""], ["/does/not/exist"]):
            self.assertEqual(self.found(restore=command).key, "backup.unreadable")


class Jobs(unittest.TestCase):
    def test_a_job_that_no_longer_ends_is_noticed(self):
        with tempfile.NamedTemporaryFile() as file:
            os.utime(file.name, (NOW - 24 * 3600,) * 2)
            self.assertEqual(probes.job(file.name, now=NOW), Result(UP, "job.up", {"at": NOW - 24 * 3600}))
            self.assertEqual(probes.job(file.name, now=NOW + 7200), Result(DOWN, "job.late", {"at": NOW - 24 * 3600}))
        self.assertEqual(probes.job(file.name, now=NOW).key, "job.never")

    def test_a_nagios_plugin(self):
        for code, state in ((0, UP), (1, WARN), (2, DOWN), (3, DOWN)):
            run = [sys.executable, "-c", f"print('LOAD - 1.2 | load=1.2\\nmore'); raise SystemExit({code})"]
            self.assertEqual(probes.command(run), Result(state, "command.says", {"text": "LOAD - 1.2"}))
        self.assertEqual(probes.command(["/does/not/exist"]).key, "command.failed")
        self.assertEqual(probes.command([sys.executable, "-c", "import time; time.sleep(2)"], timeout=0.1).key, "command.failed")


if __name__ == "__main__":
    unittest.main()
