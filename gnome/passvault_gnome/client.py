"""Blocking client of the local passvault /api/v1 (run it off the GTK main thread)."""

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from urllib.parse import quote

from .session import Session

DECRYPT_TIMEOUT = 300  # may wait at the pinentry dialog
# Writes queue behind the backend's store lock, which one sync can hold for
# ls-remote + pull + push (3 x 120 s git timeouts), plus a pinentry wait.
MUTATE_TIMEOUT = 600
QUICK_TIMEOUT = 10


class ApiError(Exception):
    def __init__(self, code: str, status: int | None = None, detail: str | None = None,
                 refused: bool = False):
        super().__init__(code if detail is None else f"{code}: {detail}")
        self.code, self.status, self.detail = code, status, detail
        # True only when the connection was refused: the request never ran.
        self.refused = refused


def entry_url(path: str, action: str | None = None) -> str:
    url = "/api/v1/entries/" + quote(path, safe="")
    return url + "/" + action if action else url


def file_url(path: str) -> str:
    return "/api/v1/files/" + quote(path, safe="/")


# No proxies: the backend is on loopback and the token must not leave it.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ApiClient:
    def __init__(self, get_session: Callable[[], Session],
                 on_auth_lost: Callable[[], None] | None = None):
        self._get_session = get_session
        self._on_auth_lost = on_auth_lost

    # -- transport -------------------------------------------------------------
    def _request(self, method: str, url: str, **kw):
        try:
            return self._once(method, url, **kw)
        except ApiError as e:
            # Retry once, only when the request provably never ran: the
            # backend is gone (refused) or was replaced (token rejected).
            if self._on_auth_lost is None or not (e.refused or e.status == 401):
                raise
        self._on_auth_lost()
        return self._once(method, url, **kw)

    def _once(self, method: str, url: str, *, json_body=None, data: bytes | None = None,
              timeout: float = QUICK_TIMEOUT, raw: bool = False):
        s = self._get_session()
        headers = {"Host": f"127.0.0.1:{s.port}", "Authorization": f"Bearer {s.token}"}
        if json_body is not None:
            data = json.dumps(json_body).encode()
            headers["Content-Type"] = "application/json"
        elif data is not None:
            headers["Content-Type"] = "application/octet-stream"
        req = urllib.request.Request(f"http://127.0.0.1:{s.port}{url}", data=data,
                                     headers=headers, method=method)
        try:
            with _opener.open(req, timeout=timeout) as resp:
                payload = resp.read()
        except urllib.error.HTTPError as e:
            raise _http_error(e) from None
        except (urllib.error.URLError, OSError) as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, TimeoutError):
                # The backend may still be working on it: not "stopped", not retried.
                raise ApiError("timeout", None, str(reason)) from None
            raise ApiError("offline", None, str(reason),
                           refused=isinstance(reason, ConnectionRefusedError)) from None
        if raw:
            return payload
        return json.loads(payload) if payload else None

    # -- API -------------------------------------------------------------------
    def health(self) -> dict:
        return self._request("GET", "/api/v1/health")

    def items(self) -> list[dict]:
        return self._request("GET", "/api/v1/items")["items"]

    def get_entry(self, path: str) -> dict:
        return self._request("GET", entry_url(path), timeout=DECRYPT_TIMEOUT)

    def otp(self, path: str) -> dict:
        return self._request("GET", entry_url(path, "otp"), timeout=DECRYPT_TIMEOUT)

    def put_entry(self, path: str, body: dict) -> None:
        self._request("PUT", entry_url(path), json_body=body, timeout=MUTATE_TIMEOUT)

    def move(self, path: str, to: str) -> str:
        return self._request("POST", entry_url(path, "move"), json_body={"to": to},
                             timeout=MUTATE_TIMEOUT)["path"]

    def delete(self, path: str) -> None:
        self._request("DELETE", entry_url(path), timeout=MUTATE_TIMEOUT)

    def get_file(self, path: str) -> bytes:
        return self._request("GET", file_url(path), timeout=DECRYPT_TIMEOUT, raw=True)

    def put_file(self, path: str, data: bytes) -> None:
        self._request("PUT", file_url(path), data=data, timeout=MUTATE_TIMEOUT)

    def generate(self, length: int = 24, symbols: bool = True) -> str:
        return self._request("POST", "/api/v1/generate",
                             json_body={"length": length, "symbols": symbols})["password"]

    def sync(self) -> dict:
        return self._request("POST", "/api/v1/sync", json_body={}, timeout=MUTATE_TIMEOUT)

    def log(self, limit: int = 20) -> list[dict]:
        return self._request("GET", f"/api/v1/log?limit={int(limit)}")["commits"]


def _http_error(e: urllib.error.HTTPError) -> ApiError:
    code, detail = None, None
    try:
        body = json.loads(e.read() or b"{}")
        if isinstance(body, dict):
            code, detail = body.get("error"), body.get("detail")
    except (ValueError, OSError):
        pass
    if e.code == 401:
        code = "unauthorized"
    return ApiError(code if isinstance(code, str) else f"http_{e.code}", e.code,
                    detail if isinstance(detail, str) else None)
