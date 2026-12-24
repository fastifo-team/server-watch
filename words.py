"""Turns results, moments and durations into sentences."""
from __future__ import annotations

from datetime import timedelta, tzinfo

import history
from i18n import Language
from probes import WARN, Result
from rounds import Change


class Words:
    def __init__(self, t: Language, now: int, zone: tzinfo | None = None):
        self.t, self.now, self.zone = t, now, zone

    def sentence(self, result: Result) -> str:
        """What a check has found. These texts name a fact, so that they also read well months later."""
        values = dict(result.values)
        if "at" in values:
            values.update(when=self.when(values["at"]), since=self.since(values["at"]))
        if "free" in values:
            values["free"] = self.size(values["free"])
        if "seconds" in values:
            values["seconds"] = self.t.number(values["seconds"], 1)
        if "n" in values:
            return self.t.count(result.key, values.pop("n"), **values)
        return self.t(result.key, **values)

    def when(self, moment: int) -> str:
        return self._moment("when", moment)

    def since(self, moment: int) -> str:
        return self._moment("since", moment)

    def _moment(self, kind: str, moment: int) -> str:
        then, today = history.moment(moment, self.zone), history.moment(self.now, self.zone).date()
        day = {today: ".today", today - timedelta(days=1): ".yesterday"}.get(then.date(), ".day")
        return self.t(kind + day, time=f"{then:%H:%M}", day=self.t.day(then.date(), year=False))

    def duration(self, seconds: int) -> str:
        if seconds < 60:
            return self.t("lasted.moment")
        minutes = round(seconds / 60)
        if minutes < 60:
            return self.t.count("lasted.minutes", minutes)
        if minutes < 24 * 60:
            hours, rest = divmod(minutes, 60)
            return self.t("lasted.both", h=hours, m=f"{rest:02d}") if rest else self.t("lasted.hours", h=hours)
        return self.t.count("lasted.days", round(minutes / 1440))

    def size(self, content: int) -> str:
        unit = 0
        while content >= 1000 and unit < 4:
            content, unit = content / 1000, unit + 1
        return f"{self.t.number(content, 1 if content < 10 and unit else 0)}\u00a0{self.t('units').split()[unit]}"

    # Messages

    def subject(self, change: Change) -> str:
        kind = "watch" if change.kind == "new" and change.result.state == WARN else change.kind
        return self.t("mail." + kind, name=change.service.name[self.t.code])

    def news(self, change: Change) -> str:
        if change.kind == "over":
            return self.t("news.over", when=self.when(change.until), lasted=self.duration(change.until - change.since))
        moments = {"when": self.when(change.since), "since": self.since(change.since)}
        return self.t("news." + change.kind, what=self.sentence(change.result), **moments)
