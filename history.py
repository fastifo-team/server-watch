"""Reads the past: how long each interruption lasted, day by day, and when a disk will be full."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, tzinfo

from probes import DOWN, WARN
from store import Incident


def moment(seconds: int, zone: tzinfo | None) -> datetime:
    return datetime.fromtimestamp(seconds, zone)


def midnight(day: date, zone: tzinfo | None) -> int:
    """The second a day begins. A day of clock change lasts 23 or 25 hours, and is counted as such."""
    return int(datetime.combine(day, time(), zone).timestamp())


def spent(incidents: list[Incident], level: str, start: int, end: int) -> int:
    """Seconds spent at this level between two moments. One service has one incident at a time."""
    return sum(
        max(0, min(end if i.ended is None else i.ended, end) - max(i.started, start))
        for i in incidents if i.level == level
    )


def days(incidents: list[Incident], first_seen: int, now: int, count: int, zone: tzinfo | None) -> list[tuple[date, str, int]]:
    """For each of the last days: the day, its worst level ("" when all went well, "none" before the watch began)
    and the seconds spent at that level."""
    today = moment(now, zone).date()
    result = []
    for ago in range(count - 1, -1, -1):
        day = today - timedelta(days=ago)
        start, end = midnight(day, zone), midnight(day + timedelta(days=1), zone)
        seen = {i.level for i in incidents if i.started < end and (i.ended is None or i.ended > start)}
        level = next((x for x in (DOWN, WARN) if x in seen), "")  # even for what began this very second
        end = min(end, now)
        result.append((day, "none" if end <= first_seen else level, spent(incidents, level, start, end)))
    return result


def available(incidents: list[Incident], start: int, end: int) -> float:
    """The share of the time, in percent, without interruption."""
    return 100 - 100 * spent(incidents, DOWN, start, end) / max(1, end - start)


def month_bounds(month: str, zone: tzinfo | None) -> tuple[int, int]:
    first = date.fromisoformat(month + "-01")
    return midnight(first, zone), midnight((first + timedelta(days=31)).replace(day=1), zone)


def full_on(points: list[tuple[str, float]], today: date, horizon: int = 365) -> date | None:
    """The day a disk reaches 100 % if it keeps filling up at the pace of these days, or None if that is far away.

    The pace is the slope of the straight line closest to all the points, so that one odd day changes little.
    """
    if len(points) < 7:
        return None
    xs = [(date.fromisoformat(day) - today).days for day, _ in points]
    ys = [value for _, value in points]
    middle_x, middle_y = sum(xs) / len(xs), sum(ys) / len(ys)
    slope = sum((x - middle_x) * (y - middle_y) for x, y in zip(xs, ys)) / sum((x - middle_x) ** 2 for x in xs)
    left = 100 - ys[-1]
    if slope <= 0 or left / slope > horizon:
        return None
    return today + timedelta(days=max(0, round(left / slope)))
