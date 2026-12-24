"""Writes the pages as plain files. Any web server can show them, best of all one that is not among those watched."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import history
import pages
import store
from i18n import LANGUAGES, Language
from probes import DOWN, UP, WARN
from settings import Settings
from words import Words


def write(w: Words, conn, settings: Settings, folder: Path, static: Path) -> list[str]:
    """Write the status page in each language, and the reports that are missing. Returns the months just reported."""
    if not (folder / "static").exists():
        shutil.copytree(static, folder / "static")
    new = []
    for code in LANGUAGES:
        words = Words(Language(w.t.texts, code), w.now, w.zone)
        page = pages.status(words, conn, settings, pages.FILES)
        _put(folder / f"{code}.html", page)
        if code == settings.language:
            _put(folder / "index.html", page)
        for month in pages.months(conn, w.now, w.zone):
            path = folder / pages.FILES.report(month, code)
            if not path.exists():
                _put(path, pages.report(words, conn, settings, month, pages.FILES))
                new.append(month)
    _put(folder / "status.json", json.dumps(summary(w, conn, settings), ensure_ascii=False, indent=2))
    return sorted(set(new))


def forget_report(folder: Path, month: str) -> None:
    for code in LANGUAGES:
        (folder / pages.FILES.report(month, code)).unlink(missing_ok=True)


def summary(w: Words, conn, settings: Settings) -> dict:
    """The state of everything, for other programs: a screen in the office, a chat command…"""
    known, code = store.services(conn), w.t.code
    start = history.midnight(history.moment(w.now, w.zone).date(), w.zone) - (pages.DAYS - 1) * 86400
    states = [known[s.id].state for s in settings.services if s.id in known]
    return {
        "state": next((level for level in (DOWN, WARN) if level in states), UP),
        "checked": _iso(store.fact(conn, "last_round"), w),
        "services": [
            {"id": s.id, "name": s.name[code], "state": known[s.id].state, "since": _iso(known[s.id].since, w),
             "found": w.sentence(known[s.id].result)}
            for s in settings.services if s.id in known
        ],
        "incidents": [
            {"number": i.id, "service": i.service, "level": i.level, "started": _iso(i.started, w), "ended": _iso(i.ended, w),
             "found": w.sentence(i.result), "note": i.note}
            for i in store.incidents(conn, start)
        ],
    }


def _iso(moment: int | None, w: Words) -> str | None:
    return None if moment is None else history.moment(moment, w.zone).astimezone(w.zone).isoformat()


def _put(path: Path, content: str) -> None:
    """Replace the file in one go: a visitor never gets half a page."""
    draft = path.with_name(path.name + ".new")
    draft.write_text(content, "utf-8")
    os.replace(draft, path)
