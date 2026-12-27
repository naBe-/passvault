"""`passvault-gui` launcher: one local server per user session, idle exit."""

import argparse
import contextlib
import os
import secrets
import signal
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from . import session_file
from .api import create_app
from .store import PassStore

STATIC_DIR = Path(__file__).parent / "static"


class _Server(uvicorn.Server):
    """uvicorn re-raises SIGTERM/SIGINT after shutdown, which would kill the
    process before session-file cleanup; we handle the signals ourselves."""

    @contextlib.contextmanager
    def capture_signals(self):
        def stop(*_):
            self.should_exit = True

        previous = {s: signal.signal(s, stop) for s in (signal.SIGTERM, signal.SIGINT)}
        try:
            yield
        finally:
            for s, h in previous.items():
                signal.signal(s, h)


def idle_expired(last_request: float, now: float, idle_seconds: float) -> bool:
    return now - last_request >= idle_seconds


def _store_dir() -> Path:
    return Path(os.environ.get("PASSWORD_STORE_DIR") or Path.home() / ".password-store")


def _open_browser(port: int, token: str) -> None:
    webbrowser.open(f"http://127.0.0.1:{port}/?token={token}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="passvault-gui", description="Local passvault web app")
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    ap.add_argument("--port", type=int, default=0, help="port on 127.0.0.1 (default: any free)")
    ap.add_argument("--idle-minutes", type=float, default=15, help="exit after this long idle")
    ap.add_argument("--check-seconds", type=float, default=30, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    existing = session_file.read()
    if existing:
        if not args.no_browser:
            _open_browser(existing["port"], existing["token"])
        return 0

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", args.port))
    sock.listen(64)
    port = sock.getsockname()[1]
    token = secrets.token_urlsafe(32)

    app = create_app(PassStore(_store_dir()), token=token, port=port,
                     static_dir=STATIC_DIR if STATIC_DIR.is_dir() else None)
    # access_log off: the login URL carries the token.
    server = _Server(uvicorn.Config(app, log_level="warning", access_log=False))

    idle_seconds = args.idle_minutes * 60

    def watch_idle():
        while not server.should_exit:
            time.sleep(args.check_seconds)
            if idle_expired(app.state.last_request, time.monotonic(), idle_seconds):
                server.should_exit = True

    try:
        session_file.write(port, token)
        threading.Thread(target=watch_idle, daemon=True).start()
        if not args.no_browser:
            _open_browser(port, token)
        server.run(sockets=[sock])
    finally:
        current = session_file.read()
        if current is None or current.get("pid") == os.getpid():
            session_file.remove()
        sock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
