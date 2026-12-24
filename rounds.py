"""One round of checks: look at everything, notice what changed, tell people.

One failure proves nothing: a change is believed after `confirm` answers in a row, both ways,
and is dated from the first of them. One message per round, however many things broke at once.
"""
from __future__ import annotations

import inspect
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

import history
import probes
import store
from probes import CHECKS, DOWN, NETWORK, UP, Result
from settings import Service, Settings
from store import Known


@dataclass(frozen=True)
class Change:
    """What deserves a message. `kind` is "new", "still" or "over"."""

    kind: str
    service: Service
    result: Result
    since: int
    until: int | None = None


def look(service: Service, now: int, before: Result | None) -> Result:
    """Run one check. A check that fails by itself is reported like anything else that is broken."""
    check = CHECKS[service.check]
    extra = {"now": now, "before": before}
    wanted = {name: value for name, value in extra.items() if name in inspect.signature(check).parameters}
    try:
        return check(**service.options, **wanted)
    except Exception as error:
        return Result(DOWN, "check.failed", {"reason": f"{type(error).__name__}: {error}"})


def play(
    conn, settings: Settings, now: int, look: Callable = look, reachable: Callable[[str], bool] = probes.reachable
) -> list[Change]:
    known = store.services(conn)
    with ThreadPoolExecutor(16) as pool:
        def answer(service):
            return look(service, now, known[service.id].result if service.id in known else None)

        results = dict(zip((s.id for s in settings.services), pool.map(answer, settings.services)))
    lost = [s.id for s in settings.services if s.check in NETWORK and results[s.id].state == DOWN]
    blind = bool(lost and settings.reference) and not reachable(settings.reference)
    changes = []
    conn.execute("BEGIN IMMEDIATE")
    with conn:
        # Without a connection of its own, the watch knows nothing about the others: it accuses nobody.
        store.set_fact(conn, "blind_since", (store.fact(conn, "blind_since") or now) if blind else None)
        for service in settings.services:
            if not (blind and service.id in lost):
                changes += _learn(conn, service, known.get(service.id), results[service.id], now, settings)
        store.set_fact(conn, "last_round", now)
    return changes


def _learn(conn, service: Service, known: Known | None, result: Result, now: int, settings: Settings) -> list[Change]:
    """Update what is known of a service with its last answer."""
    known = known or Known(service.id, now, UP, now, 0, now, result, now)
    if result.measure is not None:
        store.measure(conn, service.id, str(history.moment(now, settings.zone).date()), result.measure)
    if result.state == known.state:
        store.keep(conn, Known(service.id, known.first_seen, known.state, known.since, 0, now, result, now))
        return _remind(conn, service, result, now, settings) if result.state == DOWN else []
    doubts, first = known.doubts + 1, known.doubts_since if known.doubts else now
    if doubts < settings.confirm:
        store.keep(conn, Known(service.id, known.first_seen, known.state, known.since, doubts, first, result, now))
        return []
    store.close_incident(conn, service.id, first)
    if result.state != UP:
        store.open_incident(conn, service.id, result, first, now)
    store.keep(conn, Known(service.id, known.first_seen, result.state, first, 0, now, result, now))
    if result.state == UP:
        return [Change("over", service, result, known.since, first)]
    return [Change("new", service, result, first)]


def _remind(conn, service: Service, result: Result, now: int, settings: Settings) -> list[Change]:
    row = conn.execute("SELECT id, started, told FROM incidents WHERE service = ? AND ended IS NULL", (service.id,)).fetchone()
    if not row or now - row["told"] < settings.remind * 3600:
        return []
    conn.execute("UPDATE incidents SET told = ? WHERE id = ?", (now, row["id"]))
    return [Change("still", service, result, row["started"])]
