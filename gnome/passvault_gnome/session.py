"""Read the backend's session file: $XDG_RUNTIME_DIR/passvault/session.json."""

import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Session:
    port: int
    token: str
    pid: int


def session_path() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    root = Path(base) if base else Path.home() / ".cache" / "passvault-runtime"
    return root / "passvault" / "session.json"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_session() -> Session | None:
    p = session_path()
    try:
        st = p.stat()
        # Only trust a file that is ours and private (the backend writes 0600).
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            return None
        d = json.loads(p.read_text())
        port, token, pid = d["port"], d["token"], d["pid"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not (type(port) is int and isinstance(token, str) and type(pid) is int):
        return None
    return Session(port, token, pid) if _alive(pid) else None
