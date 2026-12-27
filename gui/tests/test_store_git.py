import subprocess

import pytest

from passvault.store import Commit, PassStore, SyncResult


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def two_clones(store, tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(origin)], check=True)
    git(store, "branch", "-M", "master")
    git(store, "remote", "add", "origin", str(origin))
    git(store, "push", "-q", "-u", "origin", "master")
    b = tmp_path / "b"
    subprocess.run(["git", "clone", "-q", str(origin), str(b)], check=True)
    return PassStore(store), PassStore(b)


def test_sync_roundtrip(two_clones):
    a, b = two_clones
    a.write("web/x", "pw\n")
    r = a.sync()
    assert isinstance(r, SyncResult) and r.ok, r.detail
    r = b.sync()
    assert r.ok, r.detail
    assert b.read("web/x") == "pw\n"


def test_sync_no_remote(store):
    r = PassStore(store).sync()
    assert r.ok is False and "no remote" in r.detail


def test_sync_unreachable_remote(store, tmp_path):
    git(store, "remote", "add", "origin", str(tmp_path / "missing.git"))
    r = PassStore(store).sync()
    assert r.ok is False and r.detail


def test_sync_conflict_leaves_clean(two_clones):
    a, b = two_clones
    a.write("same", "from a\n")
    b.write("same", "from b\n")
    assert a.sync().ok
    r = b.sync()
    assert r.ok is False
    assert not (b.store_dir / ".git" / "rebase-merge").exists()
    assert not (b.store_dir / ".git" / "rebase-apply").exists()
    assert git(b.store_dir, "status", "--porcelain") == ""
    assert b.read("same") == "from b\n"


def test_log(store):
    s = PassStore(store)
    s.write("first", "1\n")
    s.write("second", "2\n")
    assert len(s.log(1)) == 1
    c = s.log()[0]
    assert isinstance(c, Commit) and "second" in c.message and len(c.hash) >= 7 and "T" in c.date


# -- several remotes: origin (the Pi) plus mirrors -----------------------------------
@pytest.fixture
def three_way(store, tmp_path):
    pi, mirror = tmp_path / "pi.git", tmp_path / "mirror.git"
    for bare in (pi, mirror):
        subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(bare)], check=True)
    git(store, "branch", "-M", "master")
    git(store, "remote", "add", "origin", str(pi))
    git(store, "remote", "add", "mirror", str(mirror))
    git(store, "push", "-q", "-u", "origin", "master")
    git(store, "push", "-q", "mirror", "master")
    b = tmp_path / "b"
    subprocess.run(["git", "clone", "-q", str(pi), str(b)], check=True)
    git(b, "remote", "add", "mirror", str(mirror))
    return PassStore(store), PassStore(b), pi, mirror


def has(bare, path):
    r = subprocess.run(["git", "-C", str(bare), "cat-file", "-e", f"master:{path}.gpg"])
    return r.returncode == 0


def down(store, remote, tmp_path):
    git(store.store_dir, "remote", "set-url", remote, str(tmp_path / f"gone-{remote}.git"))


def up(store, remote, bare):
    git(store.store_dir, "remote", "set-url", remote, str(bare))


def test_sync_pushes_to_all_remotes(three_way):
    a, b, pi, mirror = three_way
    a.write("web/x", "pw\n")
    r = a.sync()
    assert r.ok, r.detail
    assert has(pi, "web/x") and has(mirror, "web/x")
    assert "origin/master" in r.detail and "mirror/master" in r.detail


def test_sync_pi_down_pushes_mirror(three_way, tmp_path):
    a, b, pi, mirror = three_way
    down(a, "origin", tmp_path)
    a.write("web/x", "pw\n")
    r = a.sync()
    assert r.ok, r.detail
    assert "unreachable: origin" in r.detail
    assert has(mirror, "web/x") and not has(pi, "web/x")


def test_sync_mirror_down_pushes_pi(three_way, tmp_path):
    a, b, pi, mirror = three_way
    down(a, "mirror", tmp_path)
    a.write("web/x", "pw\n")
    r = a.sync()
    assert r.ok, r.detail
    assert "unreachable: mirror" in r.detail
    assert has(pi, "web/x") and not has(mirror, "web/x")


def test_sync_reconverges_after_split(three_way, tmp_path):
    a, b, pi, mirror = three_way
    down(a, "origin", tmp_path)
    a.write("from-a", "1\n")
    assert a.sync().ok
    down(b, "mirror", tmp_path)
    b.write("from-b", "2\n")
    assert b.sync().ok
    up(a, "origin", pi)
    up(b, "mirror", mirror)
    for s in (a, b, a):
        r = s.sync()
        assert r.ok and "push failed" not in r.detail and "unreachable" not in r.detail, r.detail
    for bare in (pi, mirror):
        assert has(bare, "from-a") and has(bare, "from-b")
    for s in (a, b):
        assert s.read("from-a") == "1\n" and s.read("from-b") == "2\n"
        assert git(s.store_dir, "status", "--porcelain") == ""
        # Published commits are never rewritten, so nothing appears twice.
        subjects = git(s.store_dir, "log", "--format=%s").splitlines()
        assert sum("from-a" in x for x in subjects) == 1, subjects


def test_sync_none_reachable(three_way, tmp_path):
    a, b, pi, mirror = three_way
    down(a, "origin", tmp_path)
    down(a, "mirror", tmp_path)
    r = a.sync()
    assert r.ok is False and r.detail.startswith("cannot reach any remote"), r.detail


def test_sync_conflict_with_mirror_leaves_clean(three_way, tmp_path):
    a, b, pi, mirror = three_way
    a.write("same", "base\n")
    assert a.sync().ok
    c = tmp_path / "c"
    subprocess.run(["git", "clone", "-q", str(mirror), str(c)], check=True)
    cs = PassStore(c)
    cs.write("same", "from mirror\n")
    git(c, "push", "-q", "origin", "master")
    a.write("same", "local\n")
    r = a.sync()
    assert r.ok is False and r.detail.startswith("conflict"), r.detail
    assert not (a.store_dir / ".git" / "MERGE_HEAD").exists()
    assert not (a.store_dir / ".git" / "rebase-merge").exists()
    assert git(a.store_dir, "status", "--porcelain") == ""
    assert a.read("same") == "local\n"


def test_sync_never_rewrites_commit_published_to_a_down_remote(three_way, tmp_path):
    """A commit already on origin must not be rebased while origin is down."""
    a, b, pi, mirror = three_way
    down(a, "mirror", tmp_path)
    a.write("x", "1\n")
    assert a.sync().ok                      # x reaches the Pi only
    up(a, "mirror", mirror)
    down(b, "origin", tmp_path)
    b.write("y", "1\n")
    assert b.sync().ok                      # y reaches the mirror only
    down(a, "origin", tmp_path)
    assert a.sync().ok                      # Pi down: must merge, not rebase the published x
    a.write("x", "2\n")
    assert a.sync().ok
    up(a, "origin", pi)
    r = a.sync()                            # only A ever edited x: no conflict
    assert r.ok and "unreachable" not in r.detail, r.detail
    assert a.read("x") == "2\n" and a.read("y") == "1\n"
