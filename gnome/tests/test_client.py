import os
import socket
import string

import pytest

from passvault_gnome.client import ApiClient, ApiError, entry_url
from passvault_gnome.session import Session

OTP = "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP"


def login(secret="pw", **fields):
    return {"type": "login", "secret": secret, "fields": fields, "body": "", "otp_uri": None}


def test_entry_url_encodes_one_segment():
    assert entry_url("web/a b#?%+", "otp") == "/api/v1/entries/web%2Fa%20b%23%3F%25%2B/otp"
    assert entry_url("x") == "/api/v1/entries/x"


def test_crud_against_backend(client):
    body = login("s3cret", login="me")
    body["otp_uri"] = OTP
    client.put_entry("web/x", body)
    e = client.get_entry("web/x")
    assert e["secret"] == "s3cret" and e["otp_uri"] == OTP and e["fields"]["login"] == "me"
    code = client.otp("web/x")["code"]
    assert len(code) == 6 and code.isdigit()
    assert client.move("web/x", "web/y") == "web/y"
    client.delete("web/y")
    with pytest.raises(ApiError) as ei:
        client.get_entry("web/y")
    assert ei.value.code == "not_found" and ei.value.status == 404


@pytest.mark.parametrize("name", ["a b/ü ñ", "x/#?%+", "-lead/x"])
def test_odd_names_round_trip(client, name):
    client.put_entry(name, {"content": "pw\n"})
    assert name in [i["path"] for i in client.items()]
    assert client.get_entry(name)["secret"] == "pw"
    client.move(name, name + "2")
    assert client.get_entry(name + "2")["secret"] == "pw"
    client.delete(name + "2")
    assert name + "2" not in [i["path"] for i in client.items()]


def test_files_and_generate_and_log(client):
    client.put_file("certs/c.p12", b"\x00\x01")
    assert client.get_file("certs/c.p12") == b"\x00\x01"
    pw = client.generate(30, False)
    assert len(pw) == 30 and not set(pw) & set(string.punctuation)
    assert client.log()


def test_health(client):
    h = client.health()
    assert h["api"] == 1 and h["clipboard_clear_seconds"] == 45


def test_bad_token_is_unauthorized(backend):
    s, _ = backend
    c = ApiClient(lambda: Session(s.port, "wrong", s.pid))
    with pytest.raises(ApiError) as ei:
        c.items()
    assert ei.value.code == "unauthorized" and ei.value.status == 401


def test_offline():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    c = ApiClient(lambda: Session(port, "t", os.getpid()))
    with pytest.raises(ApiError) as ei:
        c.health()
    assert ei.value.code == "offline" and ei.value.status is None


def test_decrypt_timeout_is_long(monkeypatch):
    from passvault_gnome import client as mod
    assert mod.DECRYPT_TIMEOUT >= 300
    seen = []

    def fake_open(req, timeout):
        seen.append(timeout)
        raise mod.urllib.error.URLError(ConnectionResetError())

    monkeypatch.setattr(mod._opener, "open", fake_open)
    c = ApiClient(lambda: Session(1, "t", os.getpid()))
    with pytest.raises(ApiError):
        c.get_entry("x")
    assert seen == [mod.DECRYPT_TIMEOUT]


def test_timeout_is_not_offline(monkeypatch):
    from passvault_gnome import client as mod

    def slow(req, timeout):
        raise TimeoutError("timed out")

    monkeypatch.setattr(mod._opener, "open", slow)
    with pytest.raises(ApiError) as ei:
        ApiClient(lambda: Session(1, "t", os.getpid())).delete("x")
    assert ei.value.code == "timeout" and not ei.value.refused

    def connect_slow(req, timeout):
        raise mod.urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(mod._opener, "open", connect_slow)
    with pytest.raises(ApiError) as ei:
        ApiClient(lambda: Session(1, "t", os.getpid())).items()
    assert ei.value.code == "timeout"


def test_mutations_outlast_backend_lock(monkeypatch):
    """Writes queue behind a sync holding the store lock (up to 3 x 120 s git)."""
    from passvault_gnome import client as mod
    seen = {}

    def rec(req, timeout):
        seen[req.get_method() + " " + req.full_url.split("/api/v1/")[1].split("/")[0]] = timeout
        raise mod.urllib.error.URLError(ConnectionResetError())

    monkeypatch.setattr(mod._opener, "open", rec)
    c = ApiClient(lambda: Session(1, "t", os.getpid()))
    for call in (lambda: c.delete("x"), lambda: c.put_entry("x", {"content": "a"}), lambda: c.move("x", "y"),
                 lambda: c.put_file("x.bin", b"1"), c.sync):
        with pytest.raises(ApiError):
            call()
    assert all(t >= 600 for t in seen.values()), seen
    assert len(seen) == 5
