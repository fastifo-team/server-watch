"""Reads watch.toml: what is watched and who is told. A mistake in it is explained, never guessed."""
from __future__ import annotations

import inspect
import tomllib
from dataclasses import dataclass, field
from datetime import tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from i18n import LANGUAGES
from probes import CHECKS


class Mistake(Exception):
    """Something in the file cannot work. The message says what, and where."""


@dataclass(frozen=True)
class Service:
    id: str
    name: dict[str, str]  # one per language
    check: str
    options: dict
    help: dict[str, str] = field(default_factory=dict)  # what to do first when it breaks
    show: str = ""  # the address people know, when the one that is checked is internal

    @property
    def address(self) -> str:
        """What a person would type to see for themselves."""
        o = self.options
        if self.show:
            return self.show
        if self.check in ("certificate", "port"):
            return f"{o['host']}:{o.get('port', 443)}"
        if self.check == "command":
            return " ".join(o["run"])
        place = o.get("url") or o.get("path") or o.get("folder") or o.get("file")
        return f"{o['server']}:{place}" if o.get("server") else place


@dataclass(frozen=True)
class Settings:
    services: list[Service]
    company: str = ""
    language: str = "en"
    confirm: int = 2  # failures in a row before anyone is told
    remind: int = 24  # hours before saying again that something is still down
    reference: str = ""  # host:port that always answers, to know when the watch itself is cut off
    page: str = ""  # public address of the status page
    zone: tzinfo | None = None  # the machine's own by default
    email: dict = field(default_factory=dict)
    webhook: str = ""


def load(path: Path) -> Settings:
    try:
        return read(tomllib.loads(path.read_text("utf-8")))
    except OSError as error:
        raise Mistake(f"{path}: {error.strerror}") from None
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, Mistake) as error:
        raise Mistake(f"{path}: {error}") from None


def read(content: dict) -> Settings:
    content = dict(content)
    services = [_service(id, dict(options)) for id, options in content.pop("service", {}).items()]
    if not services:
        raise Mistake("nothing to watch: add at least one [service.…] section")
    values = {**content.pop("watch", {}), **content.pop("tell", {})}
    known = set(Settings.__dataclass_fields__) - {"services", "zone"} | {"timezone"}
    for name in [*content, *values]:
        if name not in known:
            raise Mistake(f"“{name}” is not a known setting")
    if "timezone" in values:
        try:
            values["zone"] = ZoneInfo(values.pop("timezone"))
        except (ZoneInfoNotFoundError, ValueError):
            raise Mistake("this timezone is not known, write it like “Europe/Paris”") from None
    for name, value in values.items():
        expected = type(getattr(Settings, name, {}))
        if name != "zone" and not isinstance(value, expected):
            raise Mistake(f"“{name}” should be {_KINDS[expected]}")
    if values.get("language", "en") not in LANGUAGES:
        raise Mistake(f"“language” should be one of: {', '.join(LANGUAGES)}")
    if values.get("confirm", 2) < 1:
        raise Mistake("“confirm” should be 1 or more")
    if values.get("reference") and not values["reference"].rpartition(":")[2].isdigit():
        raise Mistake("“reference” should look like 192.0.2.1:53")
    missing = {"host", "from", "to"} - set(values["email"]) if values.get("email") else ()
    if missing:
        raise Mistake(f"[tell.email] needs “{sorted(missing)[0]}”")
    return Settings(services, **values)


_KINDS = {str: "a text", int: "a whole number", dict: "a section"}


def _service(id: str, options: dict) -> Service:
    where = f"[service.{id}]"
    name, check = options.pop("name", id), options.pop("check", None)
    help, show = options.pop("help", ""), options.pop("show", "")
    if check not in CHECKS:
        raise Mistake(f"{where} “check” should be one of: {', '.join(CHECKS)}")
    accepted = inspect.signature(CHECKS[check]).parameters
    for option in options:
        if option not in accepted or accepted[option].kind is inspect.Parameter.KEYWORD_ONLY:
            raise Mistake(f"{where} “{option}” means nothing for a check of type “{check}”")
    for option, parameter in accepted.items():
        given = parameter.kind is inspect.Parameter.KEYWORD_ONLY or option in options
        if not given and parameter.default is inspect.Parameter.empty:
            raise Mistake(f"{where} “{option}” is missing")
    if check == "http" and not str(options["url"]).startswith(("http://", "https://")):
        raise Mistake(f"{where} “url” should start with http:// or https://")
    if options.get("restore") == "sqlite" and not options.get("table"):
        raise Mistake(f"{where} “table” is missing: which one should be counted once restored?")
    return Service(id, _in_each_language(name), check, options, _in_each_language(help), show)


def _in_each_language(text: str | dict) -> dict[str, str]:
    """A text is the same everywhere, unless it is written { en = "…", fr = "…" }."""
    if isinstance(text, dict):
        return {code: text.get(code) or next(iter(text.values()), "") for code in LANGUAGES}
    return dict.fromkeys(LANGUAGES, text)
