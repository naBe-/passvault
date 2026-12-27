import pytest
from fastapi.testclient import TestClient

from passvault.api import create_app
from passvault.store import PassStore

BASE = "http://127.0.0.1:8123"


@pytest.fixture
def client(store):
    return TestClient(create_app(PassStore(store), token="T", port=8123), base_url=BASE,
                      headers={"Authorization": "Bearer T"})


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "creds"
    root.mkdir()
    (root / "viva_pwd").write_text("pw1\n")
    (root / "app.py").write_text("x\n")
    (root / "node_modules").mkdir()
    return root


def test_scan_commit_shred_flow(client, folder):
    r = client.post("/api/v1/import/scan", json={"dir": str(folder)})
    assert r.status_code == 200
    data = r.json()
    assert data["source"] == "folder"
    assert data["skipped"] == [{"source": "node_modules", "reason": "folder skipped"}]
    c = next(x for x in data["candidates"] if x["source"] == "viva_pwd")
    item = {"id": c["id"], "path": c["path"], "type": c["type"]}
    r = client.post("/api/v1/import/commit", json={"session": data["session"], "items": [item]})
    assert r.json() == {"results": [{"id": c["id"], "path": "creds/viva/pwd", "ok": True, "error": None}]}
    assert client.get("/api/v1/entries/creds%2Fviva%2Fpwd").json()["secret"] == "pw1"
    r = client.post("/api/v1/import/shred", json={"session": data["session"], "ids": [c["id"]]})
    assert r.json() == {"shredded": [c["id"]], "failed": []}
    assert not (folder / "viva_pwd").exists()


def test_scan_errors(client, tmp_path):
    assert client.post("/api/v1/import/scan", json={"dir": str(tmp_path / "nope")}).json() == \
        {"error": "not_a_directory"}


def test_chrome_errors(client, tmp_path):
    assert client.post("/api/v1/import/chrome", json={"csv": str(tmp_path)}).json() == {"error": "not_a_file"}
    bad = tmp_path / "x.csv"
    bad.write_text("a,b\n1,2\n")
    r = client.post("/api/v1/import/chrome", json={"csv": str(bad)})
    assert r.status_code == 400 and r.json() == {"error": "invalid_csv"}
    latin = tmp_path / "l.csv"
    latin.write_bytes(b"url,username,password\nhttps://a,u,caf\xe9\n")
    assert client.post("/api/v1/import/chrome", json={"csv": str(latin)}).json() == {"error": "invalid_csv"}


def test_chrome_flow(client, tmp_path):
    f = tmp_path / "p.csv"
    f.write_text("name,url,username,password,note\nx,https://x.io,me,pw,\n")
    data = client.post("/api/v1/import/chrome", json={"csv": str(f)}).json()
    assert data["source"] == "chrome" and data["candidates"][0]["path"] == "web/x.io/me"
    c = data["candidates"][0]
    client.post("/api/v1/import/commit", json={"session": data["session"],
                                               "items": [{"id": c["id"], "path": c["path"], "type": "login"}]})
    assert client.post("/api/v1/import/shred", json={"session": data["session"], "ids": ["csv"]}).json() == \
        {"shredded": ["csv"], "failed": []}


def test_commit_rejection_lists_problems(client, folder):
    data = client.post("/api/v1/import/scan", json={"dir": str(folder)}).json()
    c = data["candidates"][0]
    r = client.post("/api/v1/import/commit", json={"session": data["session"], "items": [
        {"id": c["id"], "path": "../x", "type": c["type"]}]})
    assert r.status_code == 400
    assert r.json() == {"error": "invalid_items",
                        "problems": [{"id": c["id"], "path": "../x", "problem": "invalid path"}]}


def test_stale_session_is_refused(client, folder):
    old = client.post("/api/v1/import/scan", json={"dir": str(folder)}).json()
    client.post("/api/v1/import/scan", json={"dir": str(folder)})  # replaces the first session
    for url, body in (("/api/v1/import/commit", {"items": []}), ("/api/v1/import/shred", {"ids": []})):
        r = client.post(url, json={"session": old["session"], **body})
        assert r.status_code == 409 and r.json() == {"error": "stale_session"}


def test_import_needs_auth_and_csrf(store, folder):
    anon = TestClient(create_app(PassStore(store), token="T", port=8123), base_url=BASE)
    assert anon.post("/api/v1/import/scan", json={"dir": str(folder)}).status_code == 401
