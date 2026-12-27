"""Find or start the local backend (`passvault-gui --no-browser`)."""

import os
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .client import ApiClient, ApiError
from .session import Session, read_session


class BackendNotFound(Exception):
    pass


class BackendStartFailed(Exception):
    pass


def default_backend_cmd() -> list[str]:
    env = os.environ.get("PASSVAULT_GUI_CMD")
    if env:
        return shlex.split(env)
    repo_cmd = Path(__file__).resolve().parents[2] / "gui" / ".venv" / "bin" / "passvault-gui"
    if os.access(repo_cmd, os.X_OK):
        return [str(repo_cmd)]
    found = shutil.which("passvault-gui")
    if found:
        return [found]
    raise BackendNotFound("passvault-gui not found (set PASSVAULT_GUI_CMD)")


def _healthy(s: Session) -> bool:
    try:
        ApiClient(lambda: s).health()
        return True
    except ApiError:
        return False


class Backend:
    def __init__(self, cmd: list[str] | None = None, start_timeout: float = 10.0):
        self._cmd = cmd
        self._start_timeout = start_timeout
        self._session: Session | None = None
        self._lock = threading.Lock()
        self.closed = False
        self.started: list[int] = []  # pids of backends this object started

    def close(self) -> None:
        """Never start a backend from now on (the app is shutting down). Waits for a
        start already in progress, so `started` is final once this returns."""
        with self._lock:
            self.closed = True
            self._session = None

    def session(self) -> Session:
        cached = self._session
        if cached is not None:
            current = read_session()
            if current is not None and current.pid == cached.pid:
                return current
        return self.ensure()

    def invalidate(self) -> None:
        self._session = None

    def ensure(self) -> Session:
        with self._lock:
            if self.closed:
                raise BackendStartFailed("passvault is shutting down")
            s = read_session()
            if s is not None and _healthy(s):
                self._session = s
                return s
            cmd = self._cmd if self._cmd is not None else default_backend_cmd()
            try:
                proc = subprocess.Popen(cmd + ["--no-browser"], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        close_fds=True, start_new_session=True)
            except OSError as e:
                raise BackendStartFailed(str(e)) from None
            self.started.append(proc.pid)
            # Reap it when it exits, so a dead backend never looks alive (zombie).
            threading.Thread(target=proc.wait, daemon=True).start()
            end = time.monotonic() + self._start_timeout
            while time.monotonic() < end:
                s = read_session()
                if s is not None and _healthy(s):
                    self._session = s
                    return s
                if proc.poll() is not None and read_session() is None:
                    raise BackendStartFailed(f"{cmd[0]} exited with status {proc.returncode}")
                time.sleep(0.1)
            raise BackendStartFailed(f"{cmd[0]} did not start within {self._start_timeout:g} s")
