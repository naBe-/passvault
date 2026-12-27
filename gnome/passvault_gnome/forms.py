"""Entry types, form templates and API entry <-> form conversion: port of static/js/forms.js."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

TYPES = ["login", "token", "note", "key", "env", "config", "file"]
VERBATIM = {"key", "env", "config"}


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    kind: str  # secret | text | url | multiline


def _notes(label="Notes"):
    return Field("body", label, "multiline")


TEMPLATES: dict[str, list[Field]] = {
    "login": [Field("secret", "Password", "secret"), Field("login", "Username", "text"),
              Field("url", "URL", "url"), Field("otp_uri", "2FA (otpauth://)", "secret"), _notes()],
    "token": [Field("secret", "Token", "secret"), Field("service", "Service", "text"),
              Field("scope", "Scope", "text"), Field("expires", "Expires", "text"), _notes()],
    "note": [_notes("Note")],
    "key": [_notes("Content")],
    "env": [_notes("Content")],
    "config": [_notes("Content")],
    "file": [],
}

_SPECIAL = {"secret", "body", "otp_uri"}


def _field_names(type_: str) -> list[str]:
    return [f.name for f in TEMPLATES.get(type_, []) if f.name not in _SPECIAL]


def _has_otp_row(type_: str) -> bool:
    return any(f.name == "otp_uri" for f in TEMPLATES.get(type_, []))


@dataclass
class Form:
    type: str
    values: dict[str, str]
    extra_fields: list[tuple[str, str]] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    original: str | None = None  # original verbatim text
    otp_passthrough: str | None = None  # OTP of a type without a 2FA row


def entry_to_form(entry: dict) -> Form:
    type_ = entry["type"]
    fields = entry.get("fields") or {}
    names = _field_names(type_)
    values = {"secret": entry.get("secret") or "", "body": entry.get("body") or "",
              "otp_uri": entry.get("otp_uri") or ""}
    for n in names:
        values[n] = fields.get(n, "")
    original = None
    if type_ in VERBATIM:
        original = entry.get("content")
        if original is None:
            original = entry.get("body") or ""
    return Form(
        type=type_,
        values=values,
        extra_fields=[(k, v) for k, v in fields.items() if k not in names],
        order=list(fields),
        original=original,
        otp_passthrough=None if _has_otp_row(type_) else entry.get("otp_uri"),
    )


def form_to_body(form: Form) -> dict:
    type_, values = form.type, form.values
    if type_ in VERBATIM:
        return {"kind": "content", "content": restore_line_endings(form.original or "", values.get("body", ""))}
    if type_ == "note":
        return {"kind": "structured", "body": {"type": type_, "secret": None, "fields": {},
                                               "body": values.get("body", ""), "otp_uri": None}}
    names = _field_names(type_)
    extras = {k: v for k, v in form.extra_fields if k}
    original = set(form.order)
    fields: dict[str, str] = {}

    def put(k, v):
        if k not in fields:
            fields[k] = v

    for k in form.order:
        if k in names:
            put(k, values.get(k, ""))
        elif k in extras:
            put(k, extras[k])
    for k in names:
        if k not in original and values.get(k):
            put(k, values[k])
    for k, v in extras.items():
        put(k, v)
    otp = (values.get("otp_uri") or None) if _has_otp_row(type_) else form.otp_passthrough
    return {"kind": "structured", "body": {"type": type_, "secret": values.get("secret", ""),
                                           "fields": fields, "body": values.get("body", ""), "otp_uri": otp}}


def restore_line_endings(original: str, edited: str) -> str:
    """CRLF originals give CRLF edits; an unchanged edit returns the original exactly."""
    if "\r\n" not in original:
        return edited
    if edited == original.replace("\r\n", "\n"):
        return original
    all_crlf = re.search(r"(^|[^\r])\n", original) is None
    return re.sub(r"\r?\n", "\r\n", edited) if all_crlf else edited


def validate_path(path: str) -> str | None:
    if "\x00" in path or "\\" in path:
        return "Path must not contain \\ or NUL"
    p = normalize_path(path)
    if not p:
        return "Path is empty"
    for seg in p.split("/"):
        if not seg:
            return "Path has an empty folder name (//)"
        if seg.startswith("."):
            return "Folder and entry names must not start with '.'"
    return None


def suggest_path(type_: str, values: dict) -> str:
    url = values.get("url") or ""
    if type_ != "login" or not url:
        return ""
    try:
        host = urlsplit(url if "://" in url else "https://" + url).hostname
    except ValueError:
        return ""
    return f"web/{host}/{values.get('login') or 'login'}" if host else ""


def normalize_path(path: str) -> str:
    p = path.strip("/")
    return p[:-4] if p.endswith(".gpg") else p


_KEY_RE = re.compile(r"[A-Za-z][\w.-]*", re.ASCII)


def validate_extra_key(key: str, type_: str, other_keys: list[str]) -> str | None:
    if not _KEY_RE.fullmatch(key):
        return f'"{key}": keys start with a letter and use letters, digits, _ . -'
    reserved = {"type", *_SPECIAL, *(f.name for f in TEMPLATES.get(type_, []))}
    if key in reserved:
        return f'"{key}" is already a field of this entry type'
    if key in other_keys:
        return f'"{key}" is used twice'
    return None


def _norm(o):
    if isinstance(o, str):
        return re.sub(r"\r\n?", "\n", o)
    if isinstance(o, dict):
        return {k: _norm(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_norm(v) for v in o]
    return o


def is_unchanged(entry: dict, form: Form) -> bool:
    """Saving would change nothing visible: skip it, so the entry keeps its exact bytes."""
    return json.dumps(_norm(form_to_body(form))) == json.dumps(_norm(form_to_body(entry_to_form(entry))))
