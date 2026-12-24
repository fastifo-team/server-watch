"""The status page and the monthly report. The same HTML is served by the demonstration and written to files."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

import history
import store
from i18n import LANGUAGES
from probes import DOWN, UP, WARN
from settings import Service, Settings
from store import Incident
from web import Safe, tpl
from words import Words

DAYS = 90
ICONS = {
    "down": '<path d="M7 7l10 10M17 7L7 17"/>',
    "warn": '<path d="M12 5v9M12 18.5v.01"/>',
    "print": '<path d="M7 9V4h10v5M7 17H4V9h16v8h-3M7 14h10v6H7z"/>',
}


@dataclass(frozen=True)
class Site:
    """Where the pages are found: at addresses of the demonstration, or in files side by side."""

    static: str
    home: Callable[[str], str]  # language -> address
    report: Callable[[str, str], str]  # month, language -> address
    invented: bool = False


FILES = Site("static/", lambda code: f"{code}.html", lambda month, code: f"report-{month}.{code}.html")


@dataclass(frozen=True)
class Demo:
    """What the demonstration adds: buttons to break things, and the message that has just been sent."""

    broken: set[str]
    csrf: str
    message: dict | None = None


def icon(name: str) -> Safe:
    return Safe(f'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">{ICONS[name]}</svg>')


# ---------------------------------------------------------------- status


def status(w: Words, conn, settings: Settings, site: Site, demo: Demo | None = None) -> Safe:
    t, now = w.t, w.now
    known, today = store.services(conn), history.moment(now, settings.zone).date()
    past = store.incidents(conn, history.midnight(today - timedelta(days=DAYS - 1), settings.zone))
    services = [s for s in settings.services if s.id in known]
    lines = [_line(w, conn, s, known[s.id], [i for i in past if i.service == s.id], settings, demo) for s in services]
    return layout(
        w, settings, site, t("title"), "now",
        tpl(
            """{now}
<section class="lines{demo}"><h2><span class="wide">{title}</span><span class="narrow">{title_30}</span></h2>{legend}{hint}
<div class="line axis" aria-hidden="true"><ol class="ticks">{months}</ol></div><ul>{lines}</ul></section>
<section class="past"><h2>{past_title}</h2><ol>{past}</ol></section>""",
            now=_now(w, conn, settings, [(s, known[s.id]) for s in services], demo),
            demo=" demo" if demo else "", title=t("lines.title", days=DAYS), title_30=t("lines.title", days=30), legend=_legend(t),
            hint=tpl('<p class="hint">{x}</p>', x=t("demo.hint")) if demo else "",
            months=[*(_month(t, today - timedelta(days=ago)) for ago in range(DAYS - 1, 0, -1)),
                    tpl('<li class="today">{x}</li>', x=t("lines.today"))],
            lines=lines,
            past_title=t("past.title"),
            past=[_event(w, i, settings) for i in past] or tpl("<li>{x}</li>", x=t("past.none")),
        ),
        month=next(iter(months(conn, now, settings.zone)), ""),
    )


def _now(w: Words, conn, settings: Settings, services: list, demo: Demo | None) -> Safe:
    """The answer to the only question of someone who opens the page: does everything work?"""
    t = w.t
    troubles = sorted(((s, k) for s, k in services if k.state != UP), key=lambda x: x[1].state != DOWN)
    serious = sum(k.state == DOWN for _, k in troubles)
    blind = store.fact(conn, "blind_since")
    if blind:
        state, title = "warn", t("now.blind")
    elif serious:
        state, title = "down", t.count("now.down", serious)
    elif troubles:
        state, title = "warn", t.count("now.warn", len(troubles))
    else:
        state, title = "up", t("now.up")
    last = store.fact(conn, "last_round") or w.now
    return tpl(
        """<section class="now {state}"><div><h1>{title}</h1>{troubles}{blind}
<p class="checked" data-at="{at}" data-seconds="{seconds}" data-minutes="{minutes}" data-late="{late}">{checked}</p></div>{message}</section>""",
        state=state,
        title=title,
        troubles=tpl("<ul>{x}</ul>", x=[
            tpl('<li class="{k}">{i}<div><strong>{n}</strong><p>{w}. {s}</p></div></li>', k=k.state, i=icon(k.state), n=s.name[t.code],
                w=w.sentence(k.result), s=t("noticed", when=w.when(k.since))) for s, k in troubles
        ]) if troubles else "",
        blind=tpl("<p>{x}</p>", x=t("now.blind.why", since=w.since(blind))) if blind else "",
        at=last,
        seconds=t("checked.seconds"), minutes=t("checked.minutes"), late=t("checked.late"),
        checked=t("checked", when=w.when(last)),
        message=_message(w, demo.message) if demo and demo.message else "",
    )


def _message(w: Words, message: dict) -> Safe:
    return tpl(
        '<article class="mail"><p>{to}</p><h2>{subject}</h2><p class="body">{body}</p></article>',
        to=w.t("mail.sent", when=w.when(message["at"])), subject=message["subject"], body=message["body"].strip(),
    )


def _line(w: Words, conn, service: Service, known: store.Known, past: list[Incident], settings: Settings, demo: Demo | None) -> Safe:
    t, name = w.t, service.name[w.t.code]
    days = history.days(past, known.first_seen, w.now, DAYS, settings.zone)
    button = tpl(
        '<form method="post" action="/{act}/{id}"><input type="hidden" name="_csrf" value="{c}">'
        '<button class="plain" aria-label="{l}: {n}">{l}</button></form>',
        act="repair" if service.id in demo.broken else "break", id=service.id, c=demo.csrf, n=name,
        l=t("demo.repair" if service.id in demo.broken else "demo.break"),
    ) if demo else ""
    figure = _figure(w, service, known, days, past, w.now)
    if service.check == "disk":
        full = history.full_on(store.measures(conn, service.id, str(days[-1][0] - timedelta(days=30))), days[-1][0])
        figure = t("figure.full", day=t.day(full, year=False)) if full else ""
    return _row(w, name, days, past, figure, known.state, w.sentence(known.result), button)


def _row(w: Words, name: str, days: list, past: list, figure: str, state: str = UP, sentence: str = "", button: Safe | str = "") -> Safe:
    return tpl(
        """<li class="line {state}"><div class="what"><h3>{name}</h3>{sentence}</div>{days}<p class="figure">{figure}</p>{button}</li>""",
        state=state, name=name, sentence=tpl("<p>{x}</p>", x=sentence) if sentence else "", days=_days(w, name, days, past),
        figure=figure, button=button,
    )


def _days(w: Words, name: str, days: list, past: list[Incident]) -> Safe:
    """One step of light per day; the longer the interruption, the higher the bar."""
    t, cells = w.t, []
    for day, level, seconds in days:
        if level in (DOWN, WARN):
            tip = t("day." + level, lasted=w.duration(seconds))
            cells.append(tpl('<i class="{l} h{h}" data-tip="{t}"></i>', l=level, h=_height(seconds), t=tip))
        else:
            cells.append(Safe('<i class="none"></i>' if level == "none" else "<i></i>"))
    stops = [i for i in past if i.level == DOWN]
    label = t.count("days.label", len(stops), name=name, days=len(days)) if stops else t("days.none", name=name, days=len(days))
    return tpl('<div class="days" role="img" tabindex="0" aria-label="{l}" data-last="{d}">{c}</div>', l=label, d=days[-1][0], c=cells)


def _legend(t) -> Safe:
    marks = [tpl('<li><i class="{l}"></i>{x}</li>', l=level, x=t("legend." + level)) for level in ("fine", "warn", "down")]
    return tpl('<ul class="legend">{x}</ul>', x=marks)


def _height(seconds: int) -> int:
    """From 1 to 5: up to 5 minutes, 15 minutes, 1 hour, 4 hours, more."""
    return 1 + sum(seconds > 60 * limit for limit in (5, 15, 60, 240))


def _figure(w: Words, service: Service, known: store.Known, days: list, past: list[Incident], end: int) -> str:
    """What is worth remembering of these days."""
    if service.check in ("http", "port"):
        start = max(known.first_seen, history.midnight(days[0][0], w.zone))
        return w.t("figure.available", share=share(w, history.available(past, start, end)))
    if service.check in ("backup", "job"):
        seen = [level for _, level, _ in days if level != "none"]
        return w.t("figure.nights", good=sum(level != DOWN for level in seen), n=len(seen))
    return ""


def share(w: Words, percent: float) -> str:
    """Rounded down: 99.996 % is not 100 %."""
    return "100" if percent >= 100 else w.t.number(math.floor(percent * 100) / 100, 2)


def _month(t, day: date) -> Safe:
    return tpl("<li>{m}</li>", m=t.day(day, year=False).split()[1]) if day.day == 1 else Safe("<li></li>")


def _event(w: Words, incident: Incident, settings: Settings) -> Safe:
    t = w.t
    names = {s.id: s.name[t.code] for s in settings.services}
    start = history.moment(incident.started, settings.zone)
    lasted = w.duration(incident.ended - incident.started) if incident.ended else t("past.open")
    return tpl(
        """<li class="{level}"><p class="day">{day}<small>{time}</small></p>
<div><h3>{name}<span>{lasted}</span></h3><p>{what}.</p>{note}</div></li>""",
        level=incident.level, day=t.day(start.date(), year=False), time=f"{start:%H:%M}", lasted=lasted,
        name=names.get(incident.service, incident.service), what=w.sentence(incident.result),
        note=tpl('<p class="note">{x}</p>', x=incident.note) if incident.note else "",
    )


# ---------------------------------------------------------------- monthly report


def months(conn, now: int, zone) -> list[str]:
    """The months that are over and that the watch has seen, at least in part."""
    seen = [k.first_seen for k in store.services(conn).values()]
    month, found = _previous_month(history.moment(now, zone).date()), []
    while seen and history.month_bounds(month, zone)[1] > min(seen):
        found.append(month)
        month = _previous_month(date.fromisoformat(month + "-01"))
    return found


def _previous_month(day: date) -> str:
    return f"{day.replace(day=1) - timedelta(days=1):%Y-%m}"


def month_name(t, month: str) -> str:
    year, number = month.split("-")
    return f"{t('months').split()[int(number) - 1]} {year}"


def report(w: Words, conn, settings: Settings, month: str, site: Site) -> Safe:
    """What the person who pays for the servers wants to know, on one page."""
    t, (start, end) = w.t, history.month_bounds(month, settings.zone)
    known, past = store.services(conn), store.incidents(conn, start, end)
    checks = {s.id: s.check for s in settings.services}
    felt = [i for i in past if i.level == DOWN and checks.get(i.service) in ("http", "port")]
    caught = [i for i in past if i not in felt]
    lost = sum(history.spent([i], DOWN, start, end) for i in felt)
    rows = []
    for service in settings.services:
        if service.id not in known or known[service.id].first_seen >= end:
            continue
        mine = [i for i in past if i.service == service.id]
        count = history.moment(end - 1, settings.zone).day
        days = history.days(mine, known[service.id].first_seen, end - 1, count, settings.zone)
        rows.append(_row(w, service.name[t.code], days, mine, _figure(w, service, known[service.id], days, mine, end)))
    plan = _to_plan(w, conn, settings, end)
    others = [x for x in months(conn, w.now, settings.zone) if x != month]
    return layout(
        w, settings, site, month_name(t, month), "report",
        tpl(
            """<article class="sheet"><header><p>{company}</p><h1>{month}</h1><p class="lead">{lead}</p></header>
{felt}{caught}<section><h2>{table}</h2>{legend}<ul>{rows}</ul></section>{plan}</article>
<nav class="months" aria-labelledby="others"><h2 id="others">{others_title}</h2>{others}</nav>""",
            company=settings.company, month=month_name(t, month),
            lead=t.count("report.lead", len(felt), lasted=w.duration(lost)) if felt else t("report.quiet"),
            felt=_events(w, "report.felt", felt, settings), caught=_events(w, "report.caught", caught, settings),
            table=t("report.table"), legend=_legend(t), rows=rows,
            plan=tpl('<section class="plan"><h2>{h}</h2><ul>{x}</ul></section>', h=t("report.plan"),
                     x=[tpl("<li>{x}</li>", x=x) for x in plan]) if plan else "",
            others_title=t("report.others"),
            others=[tpl('<a href="{h}">{m}</a>', h=site.report(x, t.code), m=month_name(t, x)) for x in others],
        ),
        month=month,
    )


def _events(w: Words, title: str, incidents: list[Incident], settings: Settings) -> Safe | str:
    if not incidents:
        return ""
    return tpl('<section class="past"><h2>{h}</h2><ol>{x}</ol></section>', h=w.t(title), x=[_event(w, i, settings) for i in reversed(incidents)])


def _to_plan(w: Words, conn, settings: Settings, end: int) -> list[str]:
    """What will need a decision, seen from the last day of the month."""
    t, last, found = w.t, history.moment(end - 1, settings.zone).date(), []
    for service in settings.services:
        if service.check == "disk":
            points = [p for p in store.measures(conn, service.id, str(last - timedelta(days=30))) if p[0] <= str(last)]
            full = history.full_on(points, last)
            if full:
                found.append(t("plan.disk", name=service.name[t.code], used=math.floor(points[-1][1]), day=t.day(full)))
    return found


# ---------------------------------------------------------------- frame


def layout(w: Words, settings: Settings, site: Site, title: str, current: str, body: Safe, month: str) -> Safe:
    t, here = w.t, (lambda code: site.home(code) if current == "now" else site.report(month, code))
    links = [
        tpl('<a href="{h}"{c}>{x}</a>', h=href, x=t(key), c=Safe(' aria-current="page"') if key == "nav." + current else "")
        for key, href in (("nav.now", site.home(t.code)), ("nav.report", month and site.report(month, t.code))) if href
    ]
    languages = [
        tpl('<a href="{h}" lang="{c}" title="{n}"{a}>{u}</a>', h=here(code), c=code, n=name, u=code.upper(),
            a=Safe(' aria-current="true"') if code == t.code else "")
        for code, name in LANGUAGES.items()
    ]
    return tpl(
        """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · {company}</title>
<link rel="icon" href="{static}icon.svg">
<link rel="stylesheet" href="{static}base.css">
<link rel="stylesheet" href="{static}app.css">
<script src="{static}app.js" defer></script>
</head>
<body class="{current}" data-fine="{fine}" data-none="{none}">
<header class="bar">
<a class="brand" href="{home}"><img src="{static}icon.svg" alt="" width="28" height="28">{brand}<span>{app}</span></a>
<nav>{links}</nav>
<div class="langs">{languages}</div>
</header>
<main>{body}</main>
<footer class="foot"><p>{foot}</p><a href="https://fastifo.com">fastifo.com</a></footer>
</body>
</html>""",
        lang=t.code, title=title, company=settings.company, static=site.static, current=current, home=site.home(t.code),
        brand=settings.company.lower() if site.invented else settings.company, app=t("app"), links=links,
        languages=languages, body=body, foot=t("foot") if site.invented else "", fine=t("day.up"), none=t("day.none"),
    )
