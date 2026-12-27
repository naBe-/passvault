"""Typed view of pass entries, layered on the plain pass format.

Structured entries (login, token, note): secret on line 1, then ``key: value``
lines, an optional ``otpauth://`` line, then free text.
Verbatim entries (key, config, env): stored byte-for-byte, type detected
from content.
"""

import re
from dataclasses import dataclass, field

STRUCTURED_TYPES = ("login", "token", "note")
VERBATIM_TYPES = ("key", "config", "env")

_FIELD_RE = re.compile(r"^([A-Za-z][\w.-]*):[ \t]?(.*)$")
_ENV_RE = re.compile(r"^(export\s+)?[A-Za-z_][A-Za-z0-9_]*=")


@dataclass
class Entry:
    type: str
    secret: str | None
    fields: dict[str, str] = field(default_factory=dict)
    body: str = ""
    otp_uri: str | None = None


def detect_verbatim(text: str) -> str | None:
    lines = text.splitlines()
    first = next((l.strip() for l in lines if l.strip()), "")
    # PEM must lead the entry (openssl pkcs12 output starts with "Bag Attributes"),
    # so a login whose notes quote a key stays a login.
    if "-----BEGIN " in text and (first.startswith("-----BEGIN ") or first == "Bag Attributes"):
        return "key"
    if any(l.startswith("apiVersion:") for l in lines) and any(l.startswith("kind:") for l in lines):
        return "config"
    meaningful = [l for l in lines if l.strip() and not l.lstrip().startswith("#")]
    # Two or more lines: a single "Abc=xyz!" line is far more likely a password.
    if len(meaningful) >= 2 and all(_ENV_RE.match(l) for l in meaningful):
        return "env"
    return None


def parse(text: str) -> Entry:
    vtype = detect_verbatim(text)
    if vtype:
        return Entry(vtype, None, {}, text, None)

    lines = text.splitlines(keepends=True)
    first = lines[0].rstrip("\r\n") if lines else ""
    if first == "type: note":
        return Entry("note", None, {}, "".join(lines[1:]), None)

    etype, fields, otp, i = "login", {}, None, 1
    while i < len(lines):
        raw = lines[i].rstrip("\r\n")
        if raw.startswith("otpauth://"):
            if otp is not None:
                break  # a second OTP line stays verbatim in the body
            otp = raw
        else:
            m = _FIELD_RE.match(raw)
            # Stop at the first non-field line or repeated key: everything from
            # there on stays in the body, so edits never drop duplicate keys.
            if not m or m.group(1) in fields:
                break
            key, value = m.group(1), m.group(2)
            # Only "type: token" directly after the secret selects a type; any
            # other type line (unknown, "login", "note") is kept as a plain field.
            if key == "type" and value == "token" and etype == "login" and not fields:
                etype = "token"
            elif key == "type" and etype != "login":
                break
            else:
                fields[key] = value
        i += 1
    return Entry(etype, first, fields, "".join(lines[i:]), otp)


def serialize(entry: Entry) -> str:
    if entry.type in VERBATIM_TYPES:
        return entry.body
    if entry.type == "note":
        return "type: note\n" + entry.body
    out = [entry.secret or ""]
    if entry.type != "login":
        out.append(f"type: {entry.type}")
    out += [f"{k}: {v}" for k, v in entry.fields.items()]
    if entry.otp_uri:
        out.append(entry.otp_uri)
    text = "\n".join(out) + "\n"
    return text + entry.body
