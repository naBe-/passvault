"""Classify a loose credential file and turn it into pass entry content.

Kinds: token, password, labelled (one `key: value` account), multi (several
accounts), env, pem, kubeconfig, unknown. The classifier errs toward
"unknown": a file it cannot place is proposed as a note and not selected.
"""

import re
from dataclasses import dataclass, field

from .. import entry_format
from ..entry_format import Entry

_FIELD_RE = re.compile(r"^\s*([A-Za-z][\w .-]{0,40}?)\s*:(?!//)\s*(.*?)\s*$")
_USER_SLASH_RE = re.compile(r"^\s*([^:]{1,60}?)\s*:\s*([^\s/]+)\s+/\s+(\S+)\s*$")
_ENV_LINE_RE = re.compile(r"^(export\s+)?[A-Za-z_][A-Za-z0-9_]*=")
_KUBECONFIG_RE = re.compile(r"^kind:\s*Config\s*$", re.M)
_PASSWORD_KEYS = ("password", "passwd", "pass", "pwd")
_SECRET_KEYS = ("secret", "token", "key")
_USER_KEYS = ("username", "user", "user_name", "login", "email", "account")
_URL_KEYS = ("url", "host", "endpoint", "server", "website", "site", "uri")
_PASSWORD_NAME = re.compile(r"pwd|pass")
_TOKEN_NAME = re.compile(r"token|key|keu|secret|api")
_USERPASS_NAME = re.compile(r"user|account|creds|login")


@dataclass
class Account:
    secret: str | None
    fields: dict[str, str] = field(default_factory=dict)
    secret_kind: str = "password"  # "password" or "secret" (token-like key)
    notes: str = ""


@dataclass
class Proposal:
    kind: str
    type: str
    accounts: list[Account] = field(default_factory=list)


def _canon(key: str) -> str:
    k = re.sub(r"[\s-]+", "_", key.strip().lower())
    if k in _USER_KEYS or k.endswith(tuple("_" + u for u in _USER_KEYS)):
        return "login"
    if k in _URL_KEYS or k.endswith(tuple("_" + u for u in _URL_KEYS)):
        return "url"
    return k


def _secret_rank(key: str) -> int | None:
    """Lower is preferred; None when the key does not hold a secret."""
    if key in ("login", "url"):
        return None
    for i, word in enumerate(_PASSWORD_KEYS + _SECRET_KEYS):
        if word in key:
            return i
    return None


def _parse(text: str) -> tuple[list[dict[str, str]], list[str], int, int]:
    """Blocks of `key: value` fields, the other (prose) lines, field lines, content lines."""
    blocks: list[dict[str, str]] = [{}]
    notes: list[str] = []
    nfields = nlines = 0

    def put(key: str, value: str) -> None:
        if key in blocks[-1]:
            blocks.append({})
        blocks[-1][key] = value

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            blocks.append({})
            continue
        if line.startswith("#"):
            continue
        nlines += 1
        if m := _USER_SLASH_RE.match(line):
            if "login" in blocks[-1] or "password" in blocks[-1]:
                blocks.append({})
            put("login", m.group(2))
            put("password", m.group(3))
            notes.append(m.group(1))
            nfields += 1
        elif m := _FIELD_RE.match(line):
            put(_canon(m.group(1)), m.group(2))
            nfields += 1
        else:
            notes.append(line)
    return [b for b in blocks if b], notes, nfields, nlines


def _account(block: dict[str, str], shared: dict[str, str]) -> Account | None:
    ranked = [(r, k) for k in block if (r := _secret_rank(k)) is not None]
    if not ranked:
        return None
    rank, skey = min(ranked)
    merged = {**block, **{k: v for k, v in shared.items() if k not in block}}
    ordered = {k: merged[k] for k in ("login", "url") if k in merged}
    ordered.update({k: v for k, v in merged.items() if k not in ordered and k != skey})
    kind = "password" if rank < len(_PASSWORD_KEYS) else "secret"
    return Account(block[skey], ordered, kind)


def _accounts(text: str, name: str = "") -> list[Account]:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if (len(lines) == 2 and _USERPASS_NAME.search(name.lower())
            and not any(c.isspace() for c in lines[0] + lines[1]) and ":" not in lines[0]):
        return [Account(lines[1], {"login": lines[0]})]
    blocks, notes, nfields, nlines = _parse(text)
    # Mostly prose with a stray field: not a credential file we understand.
    if not blocks or nfields * 3 < nlines:
        return []
    shared: dict[str, str] = {}
    for b in blocks:
        if not _account(b, {}):
            for k, v in b.items():
                shared.setdefault(k, v)
    accounts = [a for b in blocks if (a := _account(b, shared))]
    if len(accounts) == 1 and notes:
        accounts[0].notes = "\n".join(notes) + "\n"
    return accounts


def classify(name: str, text: str) -> Proposal:
    vtype = entry_format.detect_verbatim(text)
    if vtype == "key":
        return Proposal("pem", "key")
    if vtype == "config":
        return Proposal("kubeconfig" if _KUBECONFIG_RE.search(text) else "config", "config")
    if vtype == "env":
        return Proposal("env", "env")

    lname = name.lower()
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) == 1 and lname.removesuffix(".bak").endswith("env") and _ENV_LINE_RE.match(lines[0].strip()):
        return Proposal("env", "env")

    accounts = _accounts(text, name)
    if len(accounts) >= 2:
        return Proposal("multi", "note", accounts)
    if len(accounts) == 1:
        a = accounts[0]
        login_like = a.secret_kind == "password" or "login" in a.fields
        return Proposal("labelled", "login" if login_like else "token", accounts)

    if len(lines) == 1:
        if _PASSWORD_NAME.search(lname):
            return Proposal("password", "login")
        if _TOKEN_NAME.search(lname):
            return Proposal("token", "token")
    return Proposal("unknown", "note")


def render(text: str, etype: str, name: str = "") -> str:
    """Entry content for `text` stored as `etype` (one entry)."""
    if etype in entry_format.VERBATIM_TYPES:
        return text
    if etype == "note":
        return entry_format.serialize(Entry("note", None, {}, text))
    accounts = _accounts(text, name)
    if len(accounts) == 1:
        a = accounts[0]
        return entry_format.serialize(Entry(etype, a.secret, a.fields, a.notes))
    lines = text.strip().splitlines(keepends=True)
    secret = lines[0].strip() if lines else ""
    body = "".join(lines[1:])
    if body and not body.endswith("\n"):
        body += "\n"
    return entry_format.serialize(Entry(etype, secret, {}, body))


def render_accounts(text: str, name: str = "") -> list[tuple[str, str]]:
    """(suggested name, login entry content) for each account of a multi-account file."""
    out = []
    for i, a in enumerate(_accounts(text, name), 1):
        out.append((a.fields.get("login") or str(i), entry_format.serialize(Entry("login", a.secret, a.fields, ""))))
    return out


# -- vault paths -------------------------------------------------------------------
def _segment(s: str) -> str:
    s = re.sub(r"\s+", "-", s.strip().lstrip(".").lower()).replace("/", "-")
    return s or "unnamed"


def propose_path(prefix: str, rel: str) -> str:
    """Vault path for the file at `rel` (relative to the scanned folder, '/'-separated)."""
    pre = _segment(prefix)
    parts = [p for p in rel.split("/") if p]
    if len(parts) > 1:
        return "/".join([pre] + [_segment(p) for p in parts])
    words = [w for w in re.split(r"[_\-\s]+", parts[0].lstrip(".").lower()) if w]
    if len(words) >= 3 and words[0] == pre:
        words = words[1:]
    if len(words) >= 2:
        return f"{pre}/{_segment(words[0])}/{_segment('-'.join(words[1:]))}"
    return f"{pre}/{_segment(words[0] if words else '')}"
