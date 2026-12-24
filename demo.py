"""An invented company to try the watch on: its servers run on this machine and can really be broken.

The two sites, the mail server, the backup and the nightly job are checked for real.
Only the certificate and the disk are played, since nobody wants to fill up their own.
"""
from __future__ import annotations

import gzip
import os
import random
import shutil
import socketserver
import sqlite3
import threading
from datetime import date, datetime, time, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import history
import rounds
import settings
import store
from probes import DOWN, UP, WARN, Result
from settings import Service, Settings

# name, address people know, what to do first: in English and in French
SERVICES = {
    "website": ("Website", "Site internet", "https://www.orvane.example/",
                "put the last version back, with “deploy undo” on the web server.",
                "remettre la version d'avant, avec « deploy undo » sur le serveur web."),
    "orders": ("Online orders", "Commandes en ligne", "https://orders.orvane.example/",
               "restart “orders” on server 2. Down again within the hour: call Fastifo.",
               "redémarrer « orders » sur le serveur 2. Si ça retombe dans l'heure : appeler Fastifo."),
    "mail": ("E-mail", "E-mails", "mail.orvane.example:587",
             "look at the provider's own status page before anything else.",
             "regarder la page d'état du fournisseur avant toute chose."),
    "certificate": ("Certificate of the website", "Certificat du site", "www.orvane.example:443",
                    "run the renewal by hand and read what it says.",
                    "lancer le renouvellement à la main et lire ce qu'il répond."),
    "files": ("Disk of the file server", "Disque du serveur de fichiers", "files.orvane.example:/srv",
              "empty the “to delete” folder, then archive the drawings of last year.",
              "vider le dossier « à supprimer », puis archiver les plans de l'an dernier."),
    "backup": ("Backup of the orders", "Sauvegarde des commandes", "backup.orvane.example:/srv/backups",
               "start a new backup now, without waiting for tonight.",
               "relancer une sauvegarde maintenant, sans attendre ce soir."),
    "export": ("Nightly export to the accountant", "Envoi de nuit au comptable", "erp.orvane.example:/srv/export",
               "start it again by hand before 9 am, when the accountant opens the file.",
               "le relancer à la main avant 9 h, heure où le comptable ouvre le fichier."),
}
HOUR, DAY = 3600, 86400


class LocalServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        """Python would ask the network for the name of this machine: some Macs take half a minute to answer."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Company:
    """The servers of Orvane, on this machine. `broken` holds the names of those that no longer work."""

    def __init__(self, folder: Path, now: int):
        self.folder, self.broken = folder, set()
        self.lock = threading.Lock()
        self.night = _last(now, 3, 12)
        self.sites = {name: _Site(name) for name in ("website", "orders")}
        self.mail = _Mail()
        self._make_backups()
        self._touch("export", _last(now, 3, 40))

    def settings(self) -> Settings:
        """What watch.toml would say."""
        service = {
            "website": {"check": "http", "url": self.sites["website"].url, "contains": "Orvane"},
            "orders": {"check": "http", "url": self.sites["orders"].url, "contains": "Orvane"},
            "mail": {"check": "port", "host": "127.0.0.1", "port": self.mail.port, "greeting": "220"},
            "certificate": {"check": "certificate", "host": "www.orvane.example"},
            "files": {"check": "disk", "path": "/srv", "server": "files.orvane.example"},
            "backup": {"check": "backup", "folder": str(self.folder / "backups"), "files": "*.gz",
                       "restore": "sqlite", "table": "orders", "rows": 1000},
            "export": {"check": "job", "file": str(self.folder / "export")},
        }
        for id, (name, nom, address, help, aide) in SERVICES.items():
            service[id].update(name={"en": name, "fr": nom}, show=address, help={"en": help, "fr": aide})
        content = {"watch": {"company": "Orvane", "page": "https://status.orvane.example/"}, "service": service}
        return settings.read(content)

    def look(self, service: Service, now: int, before: Result | None) -> Result:
        if service.id == "certificate":
            left = 6 if "certificate" in self.broken else 64
            return Result(WARN if left < 14 else UP, "certificate.soon" if left < 14 else "certificate.up", {"n": left}, left)
        if service.id == "files":
            state, used, free = (DOWN, 97, 58) if "files" in self.broken else (UP, 78, 432)
            return Result(state, "disk.up" if state == UP else "disk.high", {"used": used, "free": free * 10**9}, used)
        return rounds.look(service, now, before)

    def damage(self, name: str) -> None:
        self.broken.add(name)
        if name == "website":
            self.sites[name].working = False
        elif name == "orders":
            self.sites[name].stop()
        elif name == "mail":
            self.mail.working = False
        elif name == "backup":
            whole = self._backup().read_bytes()
            self._backup().write_bytes(whole[: len(whole) // 3])
            os.utime(self._backup(), (self.night, self.night))
        elif name == "export":
            self._touch("export", self.night - DAY)

    def repair(self, name: str) -> None:
        self.broken.discard(name)
        if name == "website":
            self.sites[name].working = True
        elif name == "orders":
            self.sites[name].start()
        elif name == "mail":
            self.mail.working = True
        elif name == "backup":
            self._make_backups()
        elif name == "export":
            self._touch("export", self.night + 28 * 60)

    def close(self) -> None:
        for site in self.sites.values():
            site.stop()
        self.mail.stop()

    def _touch(self, name: str, moment: int) -> None:
        (self.folder / name).touch()
        os.utime(self.folder / name, (moment, moment))

    def _backup(self) -> Path:
        return max((self.folder / "backups").iterdir())

    def _make_backups(self) -> None:
        """The backups of the last three nights: real databases, that the watch restores."""
        shutil.rmtree(self.folder / "backups", ignore_errors=True)
        (self.folder / "backups").mkdir(parents=True)
        draw = random.Random(7)
        rows = [(n, draw.randrange(2_000, 90_000)) for n in range(1, 12_481)]
        for ago in range(3):
            moment = self.night - ago * DAY
            conn = sqlite3.connect(":memory:")
            conn.execute("CREATE TABLE orders (number INTEGER PRIMARY KEY, cents INTEGER NOT NULL)")
            conn.executemany("INSERT INTO orders VALUES (?, ?)", rows[: len(rows) - 46 * ago])
            conn.commit()
            path = self.folder / "backups" / f"orders-{datetime.fromtimestamp(moment):%Y-%m-%d}.db.gz"
            path.write_bytes(gzip.compress(conn.serialize(), 1))
            os.utime(path, (moment, moment))
            conn.close()


class _Site:
    def __init__(self, name: str):
        site, self.working, self.server = self, True, None

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if site.working else 500)
                self.end_headers()
                self.wfile.write(f"<h1>Orvane</h1><p>{name}</p>".encode())

            def log_message(self, *args):
                """Stay quiet."""

        self.handler, self.port = Handler, 0
        self.start()
        self.url = f"http://127.0.0.1:{self.port}/"

    def start(self) -> None:
        if not self.server:
            self.server = LocalServer(("127.0.0.1", self.port), self.handler)
            self.port = self.server.server_port
            threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def stop(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


class _Mail:
    def __init__(self):
        mail, self.working = self, True

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.sendall(b"220 mail.orvane.example\r\n" if mail.working else b"421 Too many connections\r\n")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _last(now: int, hour: int, minute: int) -> int:
    """The last time it was that hour."""
    moment = int(datetime.combine(datetime.fromtimestamp(now), time(hour, minute)).timestamp())
    return moment if moment <= now else moment - DAY


# ---------------------------------------------------------------- the last months

# days ago, hour, how long in minutes, service, what was found, what a person wrote about it
PAST = [
    (83, (9, 14), 112, "orders", Result(DOWN, "http.status", {"status": 500}),
     ("The database had no connection left. The limit has been raised, and a check now warns before it is reached.",
      "La base de données n'avait plus de connexion libre. La limite a été relevée, et un contrôle prévient avant qu'elle soit atteinte.")),
    (66, (2, 6), 7, "website", Result(DOWN, "net.refused"),
     ("Maintenance announced by the host. Nothing to do.", "Maintenance annoncée par l'hébergeur. Rien à faire.")),
    (57, (8, 0), 1590, "files", Result(WARN, "disk.high", {"used": 86, "free": 280 * 10**9}),
     ("Old versions of the drawings moved to the archive: 540 GB freed.",
      "Anciennes versions des plans déplacées aux archives : 540 Go libérés.")),
    (45, (3, 12), 385, "backup", Result(DOWN, "backup.unreadable"),
     ("The disk that receives the backups was full, so the file was cut short. Old ones are now deleted after 60 days.",
      "Le disque qui reçoit les sauvegardes était plein et le fichier coupé. Les anciennes sont désormais effacées après 60 jours.")),
    (38, (10, 20), 48, "website", Result(WARN, "http.slow", {"seconds": 4.2}),
     ("Newsletter sent to 9,000 people at once. Pages are now kept ready instead of being rebuilt for each visit.",
      "Lettre d'information envoyée à 9 000 personnes d'un coup. Les pages sont maintenant gardées prêtes au lieu d'être refaites à chaque visite.")),
    (30, (16, 41), 23, "mail", Result(DOWN, "net.timeout", {"n": 5}),
     ("Breakdown at the mail provider.", "Panne chez le fournisseur d'e-mails.")),
    (24, (6, 0), 4710, "certificate", Result(WARN, "certificate.soon", {"n": 13}),
     ("The automatic renewal was blocked by a change in the firewall. Corrected, and renewed the same day.",
      "Le renouvellement automatique était bloqué par une modification du pare-feu. Corrigé, et renouvelé le jour même.")),
    (16, (4, 40), 262, "export", Result(DOWN, "job.late", {"at": -25}),
     ("The accountant had changed the password. Export sent again at 9 am.",
      "Le comptable avait changé le mot de passe. Envoi refait à 9 h.")),
    (9, (21, 3), 4, "orders", Result(DOWN, "net.refused"),
     ("Restart after a security update, longer than planned.", "Redémarrage après une mise à jour de sécurité, plus long que prévu.")),
]


def fill(conn, now: int, language: str = "en") -> None:
    """Four months of history, so that the page has something to show."""
    index, today, draw = ("en", "fr").index(language), date.fromtimestamp(now), random.Random(4)
    begin = history.midnight(today - timedelta(days=128), None)
    for ago, (hour, minute), minutes, service, result, notes in reversed(PAST):
        start = int(datetime.combine(today - timedelta(days=ago), time(hour, minute)).timestamp())
        if "at" in result.values:
            result = Result(result.state, result.key, {"at": start + result.values["at"] * HOUR})
        store.open_incident(conn, service, result, start, start, start + minutes * 60, notes[index])
    for ago in range(128, 0, -1):
        day = str(today - timedelta(days=ago))
        used = 86.4 - (57 - ago) * -0.05 if ago > 56 else 68.6 + (56 - ago) * 0.165
        store.measure(conn, "files", day, round(used + draw.uniform(-0.25, 0.25), 2))
        store.measure(conn, "website", day, draw.gauss(182, 12))
        store.measure(conn, "orders", day, draw.gauss(240, 18))
    for id in SERVICES:
        last = max((i.ended for i in store.incidents(conn) if i.service == id), default=begin)
        store.keep(conn, store.Known(id, begin, UP, last, 0, now, Result(UP, "http.up", {"ms": 0}), now - 60))
