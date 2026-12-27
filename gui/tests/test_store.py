import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

from passvault.errors import GpgError, InvalidPath, NotFound
from passvault.store import Item, PassStore


def git(store, *args):
    return subprocess.run(["git", "-C", str(store), *args], capture_output=True, text=True).stdout


def test_write_read_list(store):
    s = PassStore(store)
    s.write("web/github.com/pavel", "pw\nlogin: pavel\n")
    assert s.read("web/github.com/pavel") == "pw\nlogin: pavel\n"
    assert s.list() == [Item("web/github.com/pavel", "entry")]


def test_verbatim_exact_no_trailing_newline_crlf(store):
    pem = "-----BEGIN X-----\r\nAAAA\r\n-----END X-----"
    s = PassStore(store)
    s.write("keys/x", pem)
    assert s.read("keys/x") == pem


def test_unicode_and_spaces(store):
    s = PassStore(store)
    s.write("notes/my bank ПИН", "1234\n")
    assert s.read("notes/my bank ПИН") == "1234\n"


def test_overwrite(store):
    s = PassStore(store)
    s.write("a", "1\n")
    s.write("a", "2\n")
    assert s.read("a") == "2\n"


def test_move_delete_commit(store):
    s = PassStore(store)
    s.write("a", "1\n")
    s.move("a", "b/c")
    assert s.list() == [Item("b/c", "entry")]
    s.delete("b/c")
    assert s.list() == []
    assert git(store, "log", "--oneline").count("\n") >= 3
    assert git(store, "status", "--porcelain") == ""


def test_missing_raises_notfound(store):
    with pytest.raises(NotFound):
        PassStore(store).read("nope")
    with pytest.raises(NotFound):
        PassStore(store).delete("nope")


def test_invalid_path_rejected(store):
    with pytest.raises(InvalidPath):
        PassStore(store).write("../escape", "x")


def test_binary_file_roundtrip(store):
    s = PassStore(store)
    data = bytes(range(256)) * 10
    s.write_file("certs/client.p12", data)
    assert s.read_file("certs/client.p12") == data
    assert Item("certs/client.p12", "file") in s.list()
    assert git(store, "status", "--porcelain") == ""


def test_gpg_error_on_undecryptable(store, tmp_path):
    (store / "broken.gpg").write_bytes(b"not gpg data")
    with pytest.raises(GpgError):
        PassStore(store).read("broken")


def test_concurrent_writes(store):
    s = PassStore(store)
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda i: s.write(f"c/{i}", f"{i}\n"), range(16)))
    assert len(s.list()) == 16
    assert git(store, "status", "--porcelain") == ""
