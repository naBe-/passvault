"""Session file shared with local clients (GNOME app): port, token, pid.

Lives in $XDG_RUNTIME_DIR/passvault/session.json, dir 0700, file 0600.
"""

import json
import os
from pathlib import Path


def path() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    root = Path(base) if base else Path.home() / ".cache" / "passvault-runtime"
    return root / "passvault" / "session.json"


def write(port: int, token: str) -> Path:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(p.parent, 0o700)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"port": port, "token": token, "pid": os.getpid()}, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    return p


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read() -> dict | None:
    try:
        d = json.loads(path().read_text())
        if not (isinstance(d.get("port"), int) and isinstance(d.get("token"), str)
                and isinstance(d.get("pid"), int)):
            return None
    except (OSError, ValueError, AttributeError):
        return None
    return d if _alive(d["pid"]) else None


def remove() -> None:
    path().unlink(missing_ok=True)
