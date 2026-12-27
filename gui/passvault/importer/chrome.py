"""Chrome (and Firefox) password-export CSV -> login entries under web/<domain>/<username>."""

import csv
import io
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from .. import entry_format
from ..entry_format import Entry


@dataclass
class ChromeRow:
    name: str
    url: str
    username: str
    password: str
    note: str


def parse_chrome_csv(text: str) -> list[ChromeRow]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿"), newline=""))
    cols = {c.strip().lower() for c in (reader.fieldnames or [])}
    if not {"url", "username", "password"} <= cols:
        raise ValueError("not a password export: needs url, username and password columns")
    rows = []
    for rec in reader:
        r = {(k or "").strip().lower(): (v or "") for k, v in rec.items()}
        rows.append(ChromeRow(r.get("name", ""), r.get("url", ""), r.get("username", ""),
                              r.get("password", ""), r.get("note", "")))
    return rows


def _seg(s: str, lower: bool = False) -> str:
    s = re.sub(r"\s+", "-", s.strip().replace("/", "-")).lstrip(".")
    return (s.lower() if lower else s) or "unnamed"


def chrome_path(row: ChromeRow) -> str:
    parts = urlsplit(row.url.strip()) if row.url.strip() else None
    host = (parts.hostname or "") if parts else ""
    top = "android" if parts and parts.scheme == "android" else "web"
    if host.startswith("www."):
        host = host[4:]
    site = _seg(host or row.name, lower=True)
    user = _seg(row.username) if row.username.strip() else "no-username"
    return f"{top}/{site}/{user}"


def chrome_content(row: ChromeRow) -> str:
    fields = {}
    if row.username:
        fields["login"] = row.username
    if row.url:
        fields["url"] = row.url
    body = row.note.replace("\r\n", "\n")
    if body and not body.endswith("\n"):
        body += "\n"
    return entry_format.serialize(Entry("login", row.password, fields, body))
