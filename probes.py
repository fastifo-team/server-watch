"""The checks. Each one looks at one thing and says if it is fine, to watch or down.

An ordinary failure is an answer, not an exception: a site that does not reply is a result.
"""
from __future__ import annotations

import gzip
import json
import math
import re
import shlex
import shutil
import socket
import sqlite3
import ssl
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import asdict, dataclass, field
from http.client import HTTPException
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

UP, WARN, DOWN = "up", "warn", "down"
MAX_PAGE = 2 * 1024 * 1024
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]


@dataclass(frozen=True)
class Result:
    state: str
    key: str  # which sentence of texts.py says it
    values: dict = field(default_factory=dict)
    measure: float | None = None  # what is worth following from day to day

    def dump(self) -> str:
        return json.dumps(asdict(self))

    @staticmethod
    def load(text: str) -> Result:
        return Result(**json.loads(text))


# ---------------------------------------------------------------- over the network


def http(url: str, contains: str = "", slow: float = 3.0, timeout: float = 10.0) -> Result:
    """A page answers without error, in good time, and still holds the text it should."""
    started = time.monotonic()
    request = urllib.request.Request(url, headers={"User-Agent": "server-watch"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            page = b""
            while len(page) < MAX_PAGE and (piece := answer.read1(65536)):
                page += piece
                if time.monotonic() - started > timeout:  # a page sent drop by drop
                    raise TimeoutError
    except urllib.error.HTTPError as error:
        error.close()
        return Result(DOWN, "http.status", {"status": error.code})
    except (OSError, HTTPException) as error:
        return _unreachable(error, urlsplit(url).hostname, timeout)
    seconds = time.monotonic() - started
    if contains and contains not in page.decode("utf-8", "replace"):
        return Result(DOWN, "http.text", {"text": contains})
    if seconds > slow:
        return Result(WARN, "http.slow", {"seconds": round(seconds, 1)}, seconds * 1000)
    return Result(UP, "http.up", {"ms": math.ceil(seconds * 1000)}, seconds * 1000)


def certificate(
    host: str, port: int = 443, days: int = 14, authority: str = "", timeout: float = 10.0, *, now: int
) -> Result:
    """The certificate is accepted and does not expire soon. `authority` is the file of a private authority."""
    context = ssl.create_default_context(cafile=authority or None)
    try:
        with socket.create_connection((host, port), timeout) as line:
            with context.wrap_socket(line, server_hostname=host) as secured:
                end = ssl.cert_time_to_seconds(secured.getpeercert()["notAfter"])
    except OSError as error:
        return _unreachable(error, host, timeout)
    left = math.floor((end - now) / 86400)
    return Result(WARN if left < days else UP, "certificate.soon" if left < days else "certificate.up", {"n": left}, left)


def port(host: str, port: int, greeting: str = "", timeout: float = 5.0) -> Result:
    """A server accepts connections and, if asked, says what it should first (220 for e-mail)."""
    started = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout) as line:
            said = line.recv(512).decode("latin-1") if greeting else ""
    except OSError as error:
        return _unreachable(error, host, timeout)
    if not said.startswith(greeting):
        return Result(DOWN, "port.greeting")
    elapsed = (time.monotonic() - started) * 1000
    return Result(UP, "http.up", {"ms": math.ceil(elapsed)}, elapsed)


def reachable(address: str) -> bool:
    """Is the watch itself still connected? `address` is a server that never stops, as host:port."""
    host, _, number = address.rpartition(":")
    return port(host.strip("[]"), int(number)).state == UP


def _unreachable(error: Exception, host: str, timeout: float) -> Result:
    if isinstance(error, urllib.error.URLError) and isinstance(error.reason, Exception):
        error = error.reason
    if isinstance(error, ssl.SSLCertVerificationError):
        known = {10: "certificate.expired", 62: "certificate.name", 64: "certificate.name"}
        return Result(DOWN, known.get(error.verify_code, "certificate.refused"), {"reason": error.verify_message})
    if isinstance(error, TimeoutError):
        return Result(DOWN, "net.timeout", {"n": round(timeout)})
    if isinstance(error, socket.gaierror):
        return Result(DOWN, "net.name", {"host": host})
    if isinstance(error, ConnectionRefusedError):
        return Result(DOWN, "net.refused")
    return Result(DOWN, "net.error", {"reason": str(error) or type(error).__name__})


# ---------------------------------------------------------------- on the servers


def disk(path: str, server: str = "", high: float = 85, full: float = 95) -> Result:
    """The disk that holds `path`, on this machine or, through SSH, on another `server`."""
    try:
        if server:
            question = [*SSH, "--", server, "df -Pk " + shlex.quote(path)]
            answer = subprocess.run(question, capture_output=True, encoding="utf-8", errors="replace", timeout=20, check=True).stdout
            used, free = (int(n) * 1024 for n in re.search(r"\s\d+\s+(\d+)\s+(\d+)\s+\d+%", answer).groups())
        else:
            _, used, free = shutil.disk_usage(path)
    except (OSError, subprocess.SubprocessError, AttributeError):  # the last one: an answer without figures
        return Result(DOWN, "disk.unknown")
    percent = 100 * used / (used + free)
    state, key = (DOWN, "disk.high") if percent >= full else (WARN, "disk.high") if percent >= high else (UP, "disk.up")
    return Result(state, key, {"used": math.floor(percent), "free": free}, percent)


def backup(
    folder: str, files: str = "*", hours: float = 26, restore: str | list[str] = "", table: str = "", rows: int = 1,
    *, now: int, before: Result | None = None,
) -> Result:
    """The last backup is recent, not strangely small, and can really be restored.

    `restore` is "sqlite", which rebuilds the database and counts the rows of `table`,
    or a command of yours: it receives the file, restores it elsewhere and prints the number of rows found.
    Each file is restored once: the answer is kept until the next backup.
    """
    found = sorted((p.stat().st_mtime, p) for p in Path(folder).glob(files) if p.is_file())
    if not found:
        return Result(DOWN, "backup.none")
    moment, last = found[-1]
    if now - moment > hours * 3600:
        return Result(DOWN, "backup.old", {"at": int(moment)})
    size = last.stat().st_size
    mark = [last.name, int(moment), size]
    if before and before.values.get("mark") == mark:
        return before
    values = {"at": int(moment), "mark": mark}
    if restore:
        try:
            values["n"] = _restore_sqlite(last, table) if restore == "sqlite" else _restore_with(restore, last)
        except (OSError, EOFError, zlib.error, sqlite3.Error, subprocess.SubprocessError, ValueError, IndexError):
            return Result(DOWN, "backup.unreadable", values)
        if values["n"] < rows:
            return Result(DOWN, "backup.empty", values)
    if len(found) > 1 and size * 2 < found[-2][1].stat().st_size:
        return Result(WARN, "backup.small", values)
    return Result(UP, "backup.restored" if restore else "backup.up", values)


def _restore_sqlite(file: Path, table: str) -> int:
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder, "restored.db")
        with (gzip.open if file.suffix == ".gz" else open)(file, "rb") as source, copy.open("wb") as target:
            shutil.copyfileobj(source, target)
        conn = sqlite3.connect(copy)
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("damaged")
            return conn.execute('SELECT count(*) FROM "{}"'.format(table.replace('"', '""'))).fetchone()[0]
        finally:
            conn.close()


def _restore_with(command: list[str], file: Path) -> int:
    answer = subprocess.run([*command, str(file)], capture_output=True, encoding="utf-8", errors="replace", timeout=3600, check=True)
    return int(answer.stdout.split()[-1])


def job(file: str, hours: float = 25, *, now: int) -> Result:
    """A scheduled job touches `file` when it ends well. No news is bad news."""
    try:
        moment = int(Path(file).stat().st_mtime)
    except OSError:
        return Result(DOWN, "job.never")
    late = now - moment > hours * 3600
    return Result(DOWN if late else UP, "job.late" if late else "job.up", {"at": moment})


def command(run: list[str], timeout: float = 30.0) -> Result:
    """Any Nagios plugin: its exit code gives the state, its first line says why."""
    try:
        answer = subprocess.run(run, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        return Result(DOWN, "command.failed", {"reason": type(error).__name__})
    first = (answer.stdout.strip() or answer.stderr.strip()).partition("\n")[0].partition("|")[0].strip()
    return Result({0: UP, 1: WARN}.get(answer.returncode, DOWN), "command.says", {"text": first[:200]})


CHECKS: dict[str, Callable[..., Result]] = {
    "http": http, "certificate": certificate, "port": port, "disk": disk, "backup": backup, "job": job, "command": command,
}
NETWORK = {"http", "certificate", "port"}
