import pytest

from passvault.errors import InvalidPath
from passvault.paths import validate_entry_path


@pytest.mark.parametrize("p,expected", [
    ("web/github.com/pavel", "web/github.com/pavel"),
    ("web/github.com/pavel.gpg", "web/github.com/pavel"),
    ("notes/my bank ПИН", "notes/my bank ПИН"),
    ("/a/b/", "a/b"),
])
def test_valid(p, expected):
    assert validate_entry_path(p) == expected


@pytest.mark.parametrize("p", ["", "..", "a/../b", "a//b", ".git/config",
                               ".gpg-id", "a/.gpg-id", "a/\x00b", "./a", "/", "a/\\b"])
def test_invalid(p):
    with pytest.raises(InvalidPath):
        validate_entry_path(p)


def test_fixture_store_works(store, gpg_fpr):
    assert (store / ".gpg-id").read_text().strip() == gpg_fpr
    assert (store / ".git").is_dir()
