"""Localhost security layer.

- Host header must be 127.0.0.1:<port> or localhost:<port> (DNS-rebinding defence).
- /api/* needs either `Authorization: Bearer <token>` (local clients) or the
  `pv_session` cookie obtained via `GET /?token=<token>`, plus `X-CSRF-Token`
  on mutating methods.
- Hardening headers on every response.
"""

import hmac
import secrets
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

COOKIE = "pv_session"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def _eq(a: str | None, b: str) -> bool:
    return a is not None and hmac.compare_digest(a.encode(), b.encode())


def install(app: FastAPI, *, token: str, port: int) -> None:
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    sessions: dict[str, str] = {}  # session id -> csrf token
    app.state.last_request = time.monotonic()
    app.state.sessions = sessions

    def harden(resp: Response) -> Response:
        for k, v in HEADERS.items():
            resp.headers[k] = v
        return resp

    def error(status: int, code: str) -> Response:
        return harden(JSONResponse({"error": code}, status_code=status))

    @app.middleware("http")
    async def guard(request: Request, call_next):
        app.state.last_request = time.monotonic()
        if request.headers.get("host") not in allowed_hosts:
            return error(403, "bad_host")

        path = request.url.path
        if path == "/" and "token" in request.query_params:
            if not _eq(request.query_params.get("token"), token):
                return error(401, "unauthorized")
            sid = secrets.token_urlsafe(32)
            sessions[sid] = secrets.token_urlsafe(32)
            resp = RedirectResponse("/", status_code=303)
            resp.set_cookie(COOKIE, sid, httponly=True, samesite="strict", path="/")
            return harden(resp)

        if path.startswith("/api/"):
            auth = request.headers.get("authorization", "")
            if auth.startswith("Bearer "):
                if not _eq(auth[len("Bearer "):], token):
                    return error(401, "unauthorized")
                request.state.csrf = None
            else:
                sid = request.cookies.get(COOKIE)
                csrf = sessions.get(sid) if sid else None
                if csrf is None:
                    return error(401, "unauthorized")
                if request.method not in SAFE_METHODS and \
                        not _eq(request.headers.get("x-csrf-token"), csrf):
                    return error(401, "unauthorized")
                request.state.csrf = csrf

        return harden(await call_next(request))

    @app.get("/api/v1/session")
    def session(request: Request):
        return {"csrf": request.state.csrf}
