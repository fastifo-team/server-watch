"""Watches the servers of a small company: sites, certificates, disks, backups, nightly jobs.

    python3 app.py                               the demonstration: open http://127.0.0.1:8000 and break something
    python3 app.py check watch.toml              one round of checks, meant for a timer (see deploy/)
    python3 app.py note watch.toml 12 "text"     say what caused incident 12 and what was done
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

import alerts
import demo
import history
import i18n
import pages
import publish
import rounds
import store
import web
from probes import UP
from settings import Mistake, load
from texts import TEXTS
from words import Words

HERE = Path(__file__).resolve().parent
SERVED = pages.Site(
    "/static/", lambda code: f"/?lang={code}", lambda month, code: f"/reports/{month}?lang={code}", invented=True
)


# ---------------------------------------------------------------- the demonstration


def make_app(company: demo.Company, conn, secret: bytes, clock: Callable[[], float] = time.time) -> web.App:
    """The status page of the invented company, with a button to break each service."""
    app, settings = web.App(secret, HERE / "static"), company.settings()

    def words(req: web.Request) -> Words:
        return Words(i18n.Language(TEXTS, i18n.choose(req)), int(clock()), settings.zone)

    def round_of_checks(w: Words, times: int = 1) -> dict | None:
        """Play some rounds and return the message they caused, if any."""
        said = None
        for _ in range(times):
            changes = rounds.play(conn, settings, w.now, company.look)
            if changes:
                subject, body = alerts.compose(w, changes, settings.page)
                said = {"at": w.now, "subject": subject, "body": body}
        return said

    @app.get("/")
    def status(req):
        w = words(req)
        with company.lock:
            if w.now - (store.fact(conn, "last_round") or 0) >= 20:
                round_of_checks(w)
            message = req.session.pop("message", None)
            return pages.status(w, conn, settings, SERVED, pages.Demo(company.broken, req.csrf_token(), message))

    def change(req, id: str, act: Callable[[str], None]) -> web.Response:
        """Break or repair for real, then let the watch find out by itself: two rounds, as in real life."""
        if id not in demo.SERVICES:
            raise web.HTTPError(404)
        with company.lock:
            act(id)
            req.session["message"] = round_of_checks(words(req), settings.confirm)
        return web.redirect("/")

    app.post("/break/{id}")(lambda req, id: change(req, id, company.damage))
    app.post("/repair/{id}")(lambda req, id: change(req, id, company.repair))

    @app.get("/reports/{month}")
    def report(req, month):
        w = words(req)
        with company.lock:
            if month not in pages.months(conn, w.now, settings.zone):
                raise web.HTTPError(404)
            return pages.report(w, conn, settings, month, SERVED)

    @app.get("/status.json")
    def as_data(req):
        with company.lock:
            return web.as_json(publish.summary(words(req), conn, settings))

    return app


def demonstrate(port: int, language: str) -> None:
    with tempfile.TemporaryDirectory() as folder:
        now = int(time.time())
        company, conn = demo.Company(Path(folder), now), store.connect(":memory:", shared=True)
        demo.fill(conn, now, language)
        try:
            web.serve(make_app(company, conn, web.load_secret(Path(folder, "secret.key"))), port)
        finally:
            company.close()


# ---------------------------------------------------------------- the real thing


def check(config: Path, data: Path, public: Path, now: int) -> int:
    """One round: look, tell, publish. Returns the number of messages that could not leave."""
    settings = load(config)
    data.mkdir(parents=True, exist_ok=True)
    conn = store.connect(data / "watch.db")
    try:
        ways, w = alerts.channels(settings), Words(i18n.Language(TEXTS, settings.language), now, settings.zone)
        changes = rounds.play(conn, settings, now)
        new_reports = publish.write(w, conn, settings, public, HERE / "static")
        messages = [alerts.compose(w, changes, settings.page)] if changes else []
        messages += [alerts.compose_report(w, month, settings.page) for month in new_reports]
        for subject, body in messages:
            print(subject)
            for name in ways:
                store.queue(conn, name, subject, body, now)
        return alerts.deliver(conn, ways, now)
    finally:
        conn.close()


def answers(config: Path, data: Path, now: int) -> list[str]:
    """What each service answered in the last round, for a person who runs it by hand."""
    settings, conn = load(config), store.connect(data / "watch.db")
    try:
        w, known = Words(i18n.Language(TEXTS, settings.language), now, settings.zone), store.services(conn)
        return [f"{' ' if known[s.id].result.state == UP else '!'} {s.name[w.t.code]}: {w.sentence(known[s.id].result)}"
                for s in settings.services if s.id in known]
    finally:
        conn.close()


def note(config: Path, data: Path, public: Path, id: int, text: str) -> bool:
    """Keep the explanation of an incident, and have the report of its month written again."""
    settings, conn = load(config), store.connect(data / "watch.db")
    try:
        if not store.explain(conn, id, text):
            return False
        started = next(i.started for i in store.incidents(conn) if i.id == id)
        publish.forget_report(public, f"{history.moment(started, settings.zone):%Y-%m}")
        return True
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Watches the servers of a small company.")
    parser.add_argument("--port", type=int, default=8000, help="port of the demonstration")
    parser.add_argument("--lang", choices=list(i18n.LANGUAGES), default="en", help="language of the notes of the demonstration")
    actions = parser.add_subparsers(dest="action")
    for name, about in (("check", "one round of checks"), ("note", "explain an incident")):
        action = actions.add_parser(name, help=about)
        action.add_argument("config", type=Path, help="the watch.toml file")
        action.add_argument("--data", type=Path, default=HERE / "data", help="folder of the database")
        action.add_argument("--public", type=Path, default=HERE / "public", help="folder of the pages")
        if name == "note":
            action.add_argument("incident", type=int, help="its number, given by status.json")
            action.add_argument("text")
    options = parser.parse_args()
    try:
        if options.action == "check":
            unsent = check(options.config, options.data, options.public, int(time.time()))
            if sys.stdout.isatty():  # somebody is looking: the timer needs no such list
                print(*answers(options.config, options.data, int(time.time())), sep="\n")
            raise SystemExit(1 if unsent else 0)
        if options.action == "note":
            if not note(options.config, options.data, options.public, options.incident, options.text):
                raise SystemExit(f"There is no incident {options.incident}.")
            return
    except Mistake as mistake:
        raise SystemExit(str(mistake)) from None
    demonstrate(options.port, options.lang)


if __name__ == "__main__":
    main()
