from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from passvault.api import create_app
from passvault.errors import GpgError
from passvault.store import PassStore

BASE = "http://127.0.0.1:8123"
PEM = "-----BEGIN X-----\r\nAAAA\r\n-----END X-----"


def make_app(store):
    return create_app(PassStore(store), token="T", port=8123)


@pytest.fixture
def client(store):
    return TestClient(make_app(store), base_url=BASE, headers={"Authorization": "Bearer T"})


@pytest.fixture
def anon(store):
    return TestClient(make_app(store), base_url=BASE, follow_redirects=False)


def e(path):
    return "/api/v1/entries/" + quote(path, safe="")


# -- routes ---------------------------------------------------------------
def test_health(client, store):
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json() == {"api": 1, "store": str(store), "clipboard_clear_seconds": 45}


def test_put_structured_then_get(client):
    body = {"type": "login", "secret": "pw", "fields": {"login": "pavel", "url": "https://x.io"},
            "body": "note\n", "otp_uri": "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP"}
    assert client.put(e("web/x.io/pavel"), json=body).json() == {"path": "web/x.io/pavel"}
    g = client.get(e("web/x.io/pavel")).json()
    assert g["type"] == "login" and g["secret"] == "pw" and g["fields"] == body["fields"]
    assert g["otp"] is True and g["body"] == "note\n" and g["content"].startswith("pw\n")


def test_put_content_verbatim_pem_exact(client):
    assert client.put(e("keys/x"), json={"content": PEM}).status_code == 200
    g = client.get(e("keys/x")).json()
    assert g["content"] == PEM and g["type"] == "key" and g["secret"] is None


def test_put_rejects_bad_body(client):
    assert client.put(e("a"), json={"nope": 1}).status_code == 422


def test_items_lists_entries_and_files(client):
    client.put(e("a/b"), json={"content": "1\n"})
    client.put("/api/v1/files/" + quote("certs/c.p12", safe=""), content=b"\x00\x01")
    assert client.get("/api/v1/items").json() == {"items": [
        {"path": "a/b", "kind": "entry"}, {"path": "certs/c.p12", "kind": "file"}]}


def test_move_and_delete(client):
    client.put(e("a"), json={"content": "1\n"})
    assert client.post(e("a") + "/move", json={"to": "b/c"}).json() == {"path": "b/c"}
    assert client.get(e("a")).status_code == 404
    assert client.delete(e("b/c")).status_code == 204
    assert client.get("/api/v1/items").json() == {"items": []}


def test_otp_endpoint(client):
    client.put(e("o"), json={"type": "login", "secret": "pw", "fields": {}, "body": "",
                             "otp_uri": "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP"})
    r = client.get(e("o") + "/otp").json()
    assert len(r["code"]) == 6 and r["code"].isdigit() and 0 < r["remaining"] <= 30
    client.put(e("plain"), json={"content": "pw\n"})
    assert client.get(e("plain") + "/otp").status_code == 404


def test_file_upload_download_bytes_exact(client):
    data = bytes(range(256)) * 50
    url = "/api/v1/files/" + quote("certs/client.p12", safe="")
    assert client.put(url, content=data).json() == {"path": "certs/client.p12"}
    r = client.get(url)
    assert r.content == data
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")


def test_file_too_large_413(client):
    url = "/api/v1/files/" + quote("big.bin", safe="")
    assert client.put(url, content=b"x" * (10 * 1024 * 1024 + 1)).status_code == 413


def test_generate_lengths(client):
    assert len(client.post("/api/v1/generate", json={}).json()["password"]) == 24
    p = client.post("/api/v1/generate", json={"length": 40, "symbols": False}).json()["password"]
    assert len(p) == 40 and p.isalnum()
    assert client.post("/api/v1/generate", json={"length": 3}).status_code == 422


@pytest.mark.parametrize("raw", ["..%2Fx", ".git%2Fconfig", "a%2F.gpg-id"])
def test_invalid_path_400(client, raw):
    r = client.get("/api/v1/entries/" + raw)
    assert r.status_code == 400 and r.json() == {"error": "invalid_path"}


def test_missing_404(client):
    r = client.get(e("nope"))
    assert r.status_code == 404 and r.json() == {"error": "not_found"}


def test_gpg_failure_502_no_traceback(client, monkeypatch):
    client.put(e("a"), json={"content": "1\n"})

    def boom(self, path):
        raise GpgError("gpg: decryption failed: No secret key")

    monkeypatch.setattr(PassStore, "read", boom)
    r = client.get(e("a"))
    assert r.status_code == 502
    assert r.json() == {"error": "gpg_failed", "detail": "gpg: decryption failed: No secret key"}
    assert "Traceback" not in r.text


def test_unexpected_error_500_no_traceback(client, monkeypatch):
    def boom(self):
        raise RuntimeError("secret-ish internals")

    monkeypatch.setattr(PassStore, "list", boom)
    c = TestClient(client.app, base_url=BASE, headers={"Authorization": "Bearer T"},
                   raise_server_exceptions=False)
    r = c.get("/api/v1/items")
    assert r.status_code == 500 and r.json() == {"error": "internal"}
    assert "secret-ish" not in r.text


def test_sync_no_remote(client):
    r = client.post("/api/v1/sync").json()
    assert r["ok"] is False and "no remote" in r["detail"]


def test_log(client):
    client.put(e("a"), json={"content": "1\n"})
    c = client.get("/api/v1/log?limit=1").json()["commits"]
    assert len(c) == 1 and set(c[0]) == {"hash", "date", "message"}


# -- security -------------------------------------------------------------
def test_bad_host_403(client):
    r = client.get("/api/v1/health", headers={"Host": "evil.example:8123"})
    assert r.status_code == 403 and r.json() == {"error": "bad_host"}


def test_localhost_host_ok(client):
    assert client.get("/api/v1/health", headers={"Host": "localhost:8123"}).status_code == 200


def test_no_auth_401(anon):
    r = anon.get("/api/v1/health")
    assert r.status_code == 401 and r.json() == {"error": "unauthorized"}


def test_wrong_bearer_401(anon):
    assert anon.get("/api/v1/items", headers={"Authorization": "Bearer X"}).status_code == 401


def test_cookie_flow(anon):
    r = anon.get("/?token=T")
    assert r.status_code == 303 and r.headers["location"] == "/"
    sc = r.headers["set-cookie"].lower()
    assert "pv_session=" in sc and "httponly" in sc and "samesite=strict" in sc
    csrf = anon.get("/api/v1/session").json()["csrf"]
    assert csrf
    assert anon.get("/api/v1/items").status_code == 200
    assert anon.put(e("a"), json={"content": "1\n"}).status_code == 401
    assert anon.put(e("a"), json={"content": "1\n"}, headers={"X-CSRF-Token": "bad"}).status_code == 401
    assert anon.put(e("a"), json={"content": "1\n"}, headers={"X-CSRF-Token": csrf}).status_code == 200


def test_bad_login_token_401(anon):
    r = anon.get("/?token=nope")
    assert r.status_code == 401 and "set-cookie" not in r.headers


def test_forged_cookie_401(anon):
    anon.cookies.set("pv_session", "forged")
    assert anon.get("/api/v1/items").status_code == 401


@pytest.mark.parametrize("path,code", [("/api/v1/health", 200), ("/api/v1/entries/nope", 404)])
def test_security_headers_present(client, path, code):
    r = client.get(path)
    assert r.status_code == code
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["content-security-policy"] == "default-src 'self'"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"


def test_security_headers_on_rejections(anon):
    r = anon.get("/api/v1/health")
    assert r.headers["cache-control"] == "no-store"


def test_last_request_updated(client):
    before = client.app.state.last_request
    client.get("/api/v1/health")
    assert client.app.state.last_request >= before


def test_get_returns_otp_uri(client):
    uri = "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP"
    client.put(e("o"), json={"type": "login", "secret": "pw", "fields": {}, "body": "", "otp_uri": uri})
    assert client.get(e("o")).json()["otp_uri"] == uri
    client.put(e("p"), json={"content": "pw\n"})
    assert client.get(e("p")).json()["otp_uri"] is None
