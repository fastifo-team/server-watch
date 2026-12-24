"""Tells people, by e-mail and in the team's chat. A message that could not leave is kept and tried again."""
from __future__ import annotations

import json
import os
import smtplib
import ssl
import sys
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Callable

import store
from pages import FILES, month_name
from rounds import Change
from settings import Settings
from words import Words

Channel = Callable[[str, str], None]


def compose(w: Words, changes: list[Change], page: str = "") -> tuple[str, str]:
    """One message for everything that changed in the round, the most serious first."""
    changes = sorted(changes, key=lambda c: ("new", "still", "over").index(c.kind))
    subject = w.subject(changes[0])
    if len(changes) > 1:
        subject += w.t.count("mail.others", len(changes) - 1)
    parts = []
    for change in changes:
        service, lines = change.service, [w.news(change)]
        if change.kind != "over" and service.help[w.t.code]:
            lines.append(w.t("mail.help", help=service.help[w.t.code]))
        title = [service.name[w.t.code]] if len(changes) > 1 else []  # alone, it is already in the subject
        parts.append("\n".join([*title, *lines, service.address]))
    if page:
        parts.append(w.t("mail.page", page=page))
    return subject, "\n\n".join(parts) + "\n"


def compose_report(w: Words, month: str, page: str) -> tuple[str, str]:
    """The monthly report is ready."""
    subject = w.t("mail.report", month=month_name(w.t, month))
    return subject, f"{page.rstrip('/')}/{FILES.report(month, w.t.code)}\n" if page else subject + "\n"


def channels(settings: Settings) -> dict[str, Channel]:
    """The ways to tell people that are set up."""
    found: dict[str, Channel] = {}
    if settings.email:
        found["email"] = lambda subject, body: send_email(settings.email, subject, body)
    if settings.webhook:
        found["webhook"] = lambda subject, body: send_webhook(settings.webhook, subject, body)
    return found


def deliver(conn, channels: dict[str, Channel], now: int) -> int:
    """Send what is waiting. When one channel is broken, the others still speak."""
    waiting, broken = 0, set()
    for message in store.unsent(conn):
        name = message["channel"]
        try:
            if name in channels and name not in broken:
                channels[name](message["subject"], message["body"])
                store.sent(conn, message["id"], now)
                continue
        except (OSError, smtplib.SMTPException) as error:
            broken.add(name)
            print(f"{name}: {type(error).__name__}: {error}", file=sys.stderr)
        waiting += 1
    return waiting


def send_email(options: dict, subject: str, body: str) -> None:
    message = EmailMessage()
    to = options["to"] if isinstance(options["to"], list) else [options["to"]]
    message["From"], message["To"], message["Subject"] = options["from"], ", ".join(to), subject
    message["Date"], message["Message-ID"] = formatdate(localtime=True), make_msgid(domain=options["from"].split("@")[-1])
    message.set_content(body)
    # An alert must not wait: without `local_hostname`, Python asks the network for the name of this machine,
    # which takes half a minute on some Macs, or when it is the network that is down.
    with smtplib.SMTP(options["host"], options.get("port", 587), local_hostname="[127.0.0.1]", timeout=15) as smtp:
        if options.get("tls", True):
            smtp.starttls(context=ssl.create_default_context())
        if options.get("user"):
            smtp.login(options["user"], os.environ.get("WATCH_SMTP_PASSWORD", ""))
        smtp.send_message(message)


def send_webhook(url: str, subject: str, body: str) -> None:
    """The {"text": …} that Slack, Mattermost and Google Chat accept."""
    content = json.dumps({"text": f"{subject}\n\n{body}"}).encode()
    request = urllib.request.Request(url, content, {"Content-Type": "application/json"})
    urllib.request.urlopen(request, timeout=15).close()
