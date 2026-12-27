import subprocess

from desktop_harness import SCRIPTS, git, run


def bare(path):
    subprocess.run(["git", "init", "-q", "--bare", str(path)], check=True)
    return path


def remotes(store, env):
    return run(["git", "-C", str(store), "remote", "-v"], env).stdout


def configure(env, *args):
    return run([str(SCRIPTS / "configure-remotes.sh"), *args], env)


def with_old_origin(store, env, tmp_path):
    old = bare(tmp_path / "old.git")
    run(["git", "-C", str(store), "remote", "add", "origin", str(old)], env, check=True)
    branch = git(store, "symbolic-ref", "--short", "HEAD", env=env).strip()
    run(["git", "-C", str(store), "push", "-q", "-u", "origin", branch], env, check=True)
    return old, branch


def test_configure_remotes_first_run(store, env, tmp_path):
    old, branch = with_old_origin(store, env, tmp_path)
    pi = bare(tmp_path / "pi.git")
    r = configure(env, str(pi))
    assert r.returncode == 0, r.stderr
    out = remotes(store, env)
    assert f"origin\t{pi} (fetch)" in out and f"mirror\t{old} (fetch)" in out
    head = git(store, "rev-parse", "HEAD", env=env).strip()
    assert git(pi, "rev-parse", branch, env=env).strip() == head


def test_configure_remotes_idempotent(store, env, tmp_path):
    with_old_origin(store, env, tmp_path)
    pi = bare(tmp_path / "pi.git")
    assert configure(env, str(pi)).returncode == 0
    before = remotes(store, env)
    r = configure(env, str(pi))
    assert r.returncode == 0, r.stderr
    assert remotes(store, env) == before


def test_configure_remotes_explicit_mirror(store, env, tmp_path):
    pi, m = bare(tmp_path / "pi.git"), bare(tmp_path / "m.git")
    r = configure(env, str(pi), str(m))
    assert r.returncode == 0, r.stderr
    out = remotes(store, env)
    assert f"origin\t{pi} (fetch)" in out and f"mirror\t{m} (fetch)" in out


def test_configure_remotes_refuses_dirty_tree(store, env, tmp_path):
    (store / "stray.txt").write_text("x")
    pi = bare(tmp_path / "pi.git")
    r = configure(env, str(pi))
    assert r.returncode != 0 and "uncommitted" in r.stderr
    assert "origin" not in remotes(store, env)


def test_configure_remotes_refuses_unrelated_history(store, env, tmp_path):
    old, branch = with_old_origin(store, env, tmp_path)
    pi = bare(tmp_path / "pi.git")
    other = tmp_path / "other"
    run(["git", "init", "-q", "-b", branch, str(other)], env, check=True)
    (other / "x").write_text("x")
    run(["git", "-C", str(other), "add", "x"], env, check=True)
    run(["git", "-C", str(other), "commit", "-qm", "unrelated"], env, check=True)
    run(["git", "-C", str(other), "push", "-q", str(pi), branch], env, check=True)
    before = remotes(store, env)
    r = configure(env, str(pi))
    assert r.returncode != 0 and "unrelated" in r.stderr
    assert remotes(store, env) == before
