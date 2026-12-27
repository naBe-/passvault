import os
import subprocess

import pytest

from passvault.importer.session import ImportRejected, ImportSession
from passvault.store import PassStore

PEM = "-----BEGIN RSA PRIVATE KEY-----\r\nAAAA\r\n-----END RSA PRIVATE KEY-----\r\n"


def show(path):
    return subprocess.run(["pass", "show", path], capture_output=True, text=True, check=True,
                          env=os.environ).stdout


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "creds"
    (root / "keys").mkdir(parents=True)
    (root / "hetzner_api_token").write_text("tok1\n")
    (root / "viva_pwd").write_text("pw1\n")
    (root / "keys" / "id.pem").write_bytes(PEM.encode())
    (root / "mail_creds").write_text("user: a@x\npassword: pa\n\nuser: b@x\npassword: pb\n")
    (root / "app.py").write_text("print(1)\n")
    (root / "notes").write_text("call bob about it\nnext week maybe\n")
    return root


def cands(sess):
    return {c["source"]: c for c in sess.public()["candidates"]}


def item(c, **kw):
    return {"id": c["id"], "path": c["path"], "type": c["type"], **kw}


# -- proposals -------------------------------------------------------------------
def test_folder_proposals_and_defaults(store, folder):
    s = ImportSession.from_folder(PassStore(store), folder)
    c = cands(s)
    assert c["hetzner_api_token"]["path"] == "creds/hetzner/api-token"
    assert c["hetzner_api_token"]["action"] == "import" and c["hetzner_api_token"]["preview"] == "tok1\n"
    assert c["keys/id.pem"]["type"] == "key"
    assert c["app.py"]["action"] == "skip" and c["app.py"]["reason"] == "project file"
    assert c["app.py"]["preview"] == ""
    assert c["notes"]["action"] == "skip" and c["notes"]["reason"] == "not recognised"
    m = c["mail_creds"]
    assert m["kind"] == "multi" and [a["path"] for a in m["accounts"]] == \
        ["creds/mail/creds/a@x", "creds/mail/creds/b@x"]
    assert m["accounts"][0]["preview"] == "pa\nlogin: a@x\n"


def test_existing_entry_is_flagged_and_skipped(store, folder):
    ps = PassStore(store)
    ps.write("creds/viva/pwd", "old\n")
    c = cands(ImportSession.from_folder(ps, folder))["viva_pwd"]
    assert c["exists"] is True and c["action"] == "skip" and c["reason"] == "exists in vault"


# -- commit ----------------------------------------------------------------------
def test_commit_writes_verifies_and_reports(store, folder):
    s = ImportSession.from_folder(PassStore(store), folder)
    c = cands(s)
    res = s.commit([item(c["hetzner_api_token"]), item(c["keys/id.pem"]),
                    item(c["viva_pwd"], path="creds/viva/admin")])
    assert [(r["path"], r["ok"]) for r in res] == [
        ("creds/hetzner/api-token", True), ("creds/keys/id.pem", True), ("creds/viva/admin", True)]
    assert show("creds/hetzner/api-token") == "tok1\ntype: token\n"
    assert show("creds/viva/admin") == "pw1\n"
    assert subprocess.run(["pass", "show", "creds/keys/id.pem"], capture_output=True,
                          env=os.environ).stdout == PEM.encode()


def test_commit_with_changed_type(store, folder):
    s = ImportSession.from_folder(PassStore(store), folder)
    c = cands(s)["notes"]
    s.commit([item(c, type="note")])
    assert show(c["path"]) == "type: note\ncall bob about it\nnext week maybe\n"


def test_split_writes_one_login_per_account(store, folder):
    s = ImportSession.from_folder(PassStore(store), folder)
    m = cands(s)["mail_creds"]
    res = s.commit([item(m, split=True, account_paths=["mail/a", "mail/b"])])
    assert [r["path"] for r in res] == ["mail/a", "mail/b"] and all(r["ok"] for r in res)
    assert show("mail/b") == "pb\nlogin: b@x\n"


@pytest.mark.parametrize("bad, problem", [
    (lambda c: [item(c["viva_pwd"], path="dup"), item(c["keys/id.pem"], path="dup")], "duplicate path"),
    (lambda c: [item(c["viva_pwd"], path="../x")], "invalid path"),
    (lambda c: [{"id": "nope", "path": "x", "type": "login"}], "unknown id"),
    (lambda c: [item(c["viva_pwd"], type="bogus")], "invalid type"),
    (lambda c: [item(c["mail_creds"], split=True, account_paths=["only-one"])], "account paths do not match"),
    (lambda c: [item(c["viva_pwd"], split=True, account_paths=["a"])], "cannot split"),
    (lambda c: [item(c["viva_pwd"]), item(c["viva_pwd"], path="other")], "duplicate id"),
])
def test_commit_rejects_whole_batch_before_writing(store, folder, bad, problem):
    ps = PassStore(store)
    s = ImportSession.from_folder(ps, folder)
    batch = bad(cands(s))
    # a valid item first: it must not be written either
    batch.insert(0, item(cands(s)["hetzner_api_token"]))
    with pytest.raises(ImportRejected) as e:
        s.commit(batch)
    assert problem in [p["problem"] for p in e.value.problems]
    assert ps.list() == []


def test_existing_path_needs_overwrite(store, folder):
    ps = PassStore(store)
    s = ImportSession.from_folder(ps, folder)
    c = cands(s)["viva_pwd"]
    ps.write(c["path"], "old\n")
    with pytest.raises(ImportRejected) as e:
        s.commit([item(c)])
    assert e.value.problems[0]["problem"] == "exists"
    assert s.commit([item(c, overwrite=True)])[0]["ok"] is True
    assert show(c["path"]) == "pw1\n"


def test_failed_verification_is_reported(store, folder, monkeypatch):
    ps = PassStore(store)
    s = ImportSession.from_folder(ps, folder)
    c = cands(s)["viva_pwd"]
    monkeypatch.setattr(ps, "read", lambda path: "tampered\n")
    r = s.commit([item(c)])[0]
    assert r["ok"] is False and r["error"] == "verification failed"
    assert s.shred([c["id"]])["failed"] == [{"id": c["id"], "error": "not verified"}]


# -- shred -----------------------------------------------------------------------
def test_shred_only_verified_unchanged_sources(store, folder):
    s = ImportSession.from_folder(PassStore(store), folder)
    c = cands(s)
    s.commit([item(c["viva_pwd"]), item(c["hetzner_api_token"])])
    (folder / "hetzner_api_token").write_text("changed since the scan\n")
    out = s.shred([c["viva_pwd"]["id"], c["hetzner_api_token"]["id"], c["keys/id.pem"]["id"]])
    assert out["shredded"] == [c["viva_pwd"]["id"]]
    assert out["failed"] == [{"id": c["hetzner_api_token"]["id"], "error": "changed since the scan"},
                             {"id": c["keys/id.pem"]["id"], "error": "not verified"}]
    assert not (folder / "viva_pwd").exists() and (folder / "hetzner_api_token").exists()


# -- chrome ----------------------------------------------------------------------
CSV = ("name,url,username,password,note\n"
       "a,https://www.example.com/,me,pw1,\n"
       "a2,https://example.com/other,me,pw1,\n"      # same path, same password: duplicate
       "a3,https://example.com/x,me,pw2,\n"          # same path, other password: suffixed
       "b,https://b.example/,you,pw3,hi\n")


def test_chrome_proposals(store, tmp_path):
    f = tmp_path / "Chrome Passwords.csv"
    f.write_text(CSV)
    c = ImportSession.from_chrome(PassStore(store), f).public()["candidates"]
    assert [(x["path"], x["action"]) for x in c] == [
        ("web/example.com/me", "import"), ("web/example.com/me", "skip"),
        ("web/example.com/me-2", "import"), ("web/b.example/you", "import")]
    assert c[1]["reason"] == "duplicate" and c[0]["type"] == "login" and c[0]["type_locked"] is True
    assert c[3]["preview"] == "pw3\nlogin: you\nurl: https://b.example/\nhi\n"


def test_chrome_commit_then_shred_csv(store, tmp_path):
    f = tmp_path / "pw.csv"
    f.write_text(CSV)
    s = ImportSession.from_chrome(PassStore(store), f)
    assert s.shred(["csv"])["failed"] == [{"id": "csv", "error": "not verified"}]
    chosen = [item(x) for x in s.public()["candidates"] if x["action"] == "import"]
    assert all(r["ok"] for r in s.commit(chosen))
    assert show("web/b.example/you") == "pw3\nlogin: you\nurl: https://b.example/\nhi\n"
    assert s.shred(["csv"]) == {"shredded": ["csv"], "failed": []}
    assert not f.exists()


def test_chrome_rejects_type_change(store, tmp_path):
    f = tmp_path / "pw.csv"
    f.write_text(CSV)
    s = ImportSession.from_chrome(PassStore(store), f)
    with pytest.raises(ImportRejected):
        s.commit([item(s.public()["candidates"][0], type="note")])
