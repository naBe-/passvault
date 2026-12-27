"""Regression tests for the final-review findings."""
import os
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from passvault.api import create_app
from passvault.entry_format import parse, serialize
from passvault.errors import InvalidPath
from passvault.store import PassStore

BASE = "http://127.0.0.1:8123"


@pytest.fixture
def client(store):
    return TestClient(create_app(PassStore(store), token="T", port=8123), base_url=BASE,
                      headers={"Authorization": "Bearer T"})


def e(path):
    return "/api/v1/entries/" + quote(path, safe="")


# 1. structured PUT with a verbatim type must not silently drop data
def test_structured_verbatim_type_with_secret_rejected(client):
    r = client.put(e("k"), json={"type": "key", "secret": "PW", "fields": {"a": "b"}, "body": "BODY"})
    assert r.status_code == 422
    assert client.get(e("k")).status_code == 404


# 2. repeated field keys survive a structured edit
def test_repeated_keys_roundtrip(client):
    client.put(e("r"), json={"content": "pw\nurl: a\nurl: b\n"})
    g = client.get(e("r")).json()
    client.put(e("r"), json={k: g[k] for k in ("type", "secret", "fields", "body")})
    assert client.get(e("r")).json()["content"] == "pw\nurl: a\nurl: b\n"


# 3. malformed input is a 400, not a 500
def test_bad_percent_encoding_400(client):
    r = client.get("/api/v1/entries/%ff")
    assert r.status_code == 400 and r.json() == {"error": "invalid_path"}


def test_bad_content_length_400(client):
    r = client.put("/api/v1/files/" + quote("a.bin", safe=""), content=b"x",
                   headers={"Content-Length": "abc"})
    assert r.status_code == 400


# 4. passwords that look like env / logins with a PEM in the notes stay logins
def test_single_line_with_equals_is_login():
    assert parse("Abc=xyz!").type == "login"
    assert parse("Abc=xyz!\n").secret == "Abc=xyz!"


def test_two_line_env_still_env():
    assert parse("A=1\nB=2\n").type == "env"


def test_login_with_pem_in_notes_stays_login():
    e_ = parse("pw\nlogin: me\nsee key:\n-----BEGIN X-----\nAA\n-----END X-----\n")
    assert e_.type == "login" and e_.secret == "pw"


def test_pem_with_bag_attributes_is_key():
    assert parse("Bag Attributes\n    localKeyID: 01\n-----BEGIN CERTIFICATE-----\nAA\n-----END CERTIFICATE-----\n").type == "key"


# 5. unknown type values round-trip
def test_unknown_type_roundtrip(client):
    client.put(e("u"), json={"content": "pw\ntype: ssh\nhost: x\n"})
    g = client.get(e("u")).json()
    assert g["type"] == "login"
    r = client.put(e("u"), json={k: g[k] for k in ("type", "secret", "fields", "body")})
    assert r.status_code == 200
    assert client.get(e("u")).json()["content"] == "pw\ntype: ssh\nhost: x\n"


# 6. entry names starting with '-' are names, not options
def test_dash_names(store):
    s = PassStore(store)
    s.write("-c", "secret\n")
    assert s.read("-c") == "secret\n"
    s.move("-c", "--help")
    assert s.read("--help") == "secret\n"
    s.delete("--help")
    assert s.list() == []


# 7. writes never follow symlinks out of the store
def test_write_file_symlink_target_rejected(store, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    os.symlink(outside, store / "evil.pdf.gpg")
    with pytest.raises(InvalidPath):
        PassStore(store).write_file("evil.pdf", b"data")
    assert outside.read_text() == "keep"


def test_write_through_symlinked_dir_rejected(store, tmp_path):
    outdir = tmp_path / "outdir"
    outdir.mkdir()
    os.symlink(outdir, store / "linked")
    with pytest.raises(InvalidPath):
        PassStore(store).write("linked/x", "pw\n")
    assert list(outdir.iterdir()) == []


@pytest.mark.parametrize("text", [
    "pw\ntype: note\nx: y\n",
    "pw\ntype: login\nlogin: me\n",
    "pw\notpauth://totp/a?secret=AA\notpauth://totp/b?secret=BB\n",
    "pw\nlogin: me\ntype: token\n",
])
def test_structured_roundtrip_is_lossless(text):
    assert serialize(parse(text)) == text


# frontend-review: backend items
def test_download_unicode_filename(client):
    url = "/api/v1/files/" + quote("files/сертификат.p12", safe="")
    assert client.put(url, content=b"\x00\x01").status_code == 200
    r = client.get(url)
    assert r.status_code == 200 and r.content == b"\x00\x01"
    assert "filename*=UTF-8''%D1%81%D0%B5%D1%80" in r.headers["content-disposition"]


def test_otp_line_after_notes_detected(client):
    content = "pw\nlogin: x\nsome note\notpauth://totp/x?secret=JBSWY3DPEHPK3PXP\n"
    client.put(e("pass-otp-append"), json={"content": content})
    g = client.get(e("pass-otp-append")).json()
    assert g["otp"] is True and g["otp_uri"] is None and "otpauth://" in g["body"]
    r = client.get(e("pass-otp-append") + "/otp")
    assert r.status_code == 200 and len(r.json()["code"]) == 6
