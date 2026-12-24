"""What the watch remembers: the state of each service, the incidents, one figure a day, the messages.

Moments are whole seconds since 1970, so that no change of clock can stretch or shorten an incident.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from probes import Result

SCHEMA = """
CREATE TABLE IF NOT EXISTS services (
    id TEXT PRIMARY KEY,
    first_seen INTEGER NOT NULL,
    state TEXT NOT NULL,              -- the confirmed state
    since INTEGER NOT NULL,
    doubts INTEGER NOT NULL,          -- answers in a row that say otherwise
    doubts_since INTEGER NOT NULL,
    result TEXT NOT NULL,             -- the last answer
    checked INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY,
    service TEXT NOT NULL,
    level TEXT NOT NULL,
    result TEXT NOT NULL,
    started INTEGER NOT NULL,
    ended INTEGER,
    told INTEGER NOT NULL,            -- when people last heard about it
    note TEXT NOT NULL DEFAULT ''     -- what caused it and what was done, written by a person
);
CREATE INDEX IF NOT EXISTS incidents_by_start ON incidents (started);
CREATE TABLE IF NOT EXISTS measures (
    service TEXT NOT NULL,
    day TEXT NOT NULL,
    total REAL NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (service, day)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    at INTEGER NOT NULL,
    channel TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    sent INTEGER
);
CREATE TABLE IF NOT EXISTS facts (name TEXT PRIMARY KEY, value INTEGER);
"""


@dataclass(frozen=True)
class Known:
    """What is known of a service."""

    id: str
    first_seen: int
    state: str
    since: int
    doubts: int
    doubts_since: int
    result: Result
    checked: int


@dataclass(frozen=True)
class Incident:
    id: int
    service: str
    level: str
    result: Result
    started: int
    ended: int | None
    told: int
    note: str = ""


def connect(path: Path | str, shared: bool = False) -> sqlite3.Connection:
    """`shared` between threads, for the demonstration, which lets only one of them in at a time."""
    conn = sqlite3.connect(path, timeout=20, isolation_level=None, check_same_thread=not shared)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def services(conn) -> dict[str, Known]:
    rows = conn.execute("SELECT * FROM services")
    return {row["id"]: Known(**{**row, "result": Result.load(row["result"])}) for row in rows}


def keep(conn, known: Known) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO services VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (known.id, known.first_seen, known.state, known.since, known.doubts, known.doubts_since,
         known.result.dump(), known.checked),
    )


def incidents(conn, start: int = 0, end: int | None = None) -> list[Incident]:
    """The incidents that touch a period, the latest first."""
    rows = conn.execute(
        "SELECT * FROM incidents WHERE (ended IS NULL OR ended > ?) AND started < ? ORDER BY started DESC, id DESC",
        (start, end if end is not None else 1 << 60),
    )
    return [Incident(**{**row, "result": Result.load(row["result"])}) for row in rows]


def open_incident(conn, service: str, result: Result, started: int, told: int, ended: int | None = None, note: str = "") -> None:
    conn.execute(
        "INSERT INTO incidents (service, level, result, started, ended, told, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (service, result.state, result.dump(), started, ended, told, note),
    )


def close_incident(conn, service: str, ended: int) -> None:
    conn.execute("UPDATE incidents SET ended = ? WHERE service = ? AND ended IS NULL", (ended, service))


def explain(conn, id: int, note: str) -> bool:
    return conn.execute("UPDATE incidents SET note = ? WHERE id = ?", (note.strip(), id)).rowcount == 1


def measure(conn, service: str, day: str, value: float) -> None:
    conn.execute(
        "INSERT INTO measures VALUES (?, ?, ?, 1) "
        "ON CONFLICT DO UPDATE SET total = total + excluded.total, count = count + 1",
        (service, day, value),
    )


def measures(conn, service: str, since: str) -> list[tuple[str, float]]:
    """The average of each day."""
    rows = conn.execute(
        "SELECT day, total / count AS average FROM measures WHERE service = ? AND day >= ? ORDER BY day", (service, since)
    )
    return [(row["day"], row["average"]) for row in rows]


def queue(conn, channel: str, subject: str, body: str, at: int) -> int:
    values = (at, channel, subject, body)
    return conn.execute("INSERT INTO messages (at, channel, subject, body) VALUES (?, ?, ?, ?)", values).lastrowid


def unsent(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM messages WHERE sent IS NULL ORDER BY id").fetchall()


def sent(conn, id: int, at: int) -> None:
    conn.execute("UPDATE messages SET sent = ? WHERE id = ?", (at, id))


def fact(conn, name: str) -> int | None:
    row = conn.execute("SELECT value FROM facts WHERE name = ?", (name,)).fetchone()
    return row["value"] if row else None


def set_fact(conn, name: str, value: int | None) -> None:
    conn.execute("INSERT OR REPLACE INTO facts VALUES (?, ?)", (name, value))
