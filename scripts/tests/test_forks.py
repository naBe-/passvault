"""forks.sh against a throwaway superproject whose submodule comes from local repos."""
import os
import subprocess
from pathlib import Path

import pytest

from desktop_harness import SCRIPTS, run

FORKS = str(SCRIPTS / "forks.sh")


def g(cwd, *args, env):
    r = run(["git", "-C", str(cwd), *args], env)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def world(tmp_path):
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home"), "LANG": "C.UTF-8",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t.invalid", "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
           "GIT_CONFIG_NOSYSTEM": "1"}
    (tmp_path / "home").mkdir()
    (tmp_path / "gitconfig").write_text("[protocol \"file\"]\n\tallow = always\n[init]\n\tdefaultBranch = main\n")
    up = tmp_path / "upstream"
    up.mkdir()
    g(up, "init", "-q", env=env)
    for tag in ("1.0", "1.1"):
        (up / "f").write_text(tag)
        g(up, "add", "f", env=env)
        g(up, "commit", "-qm", tag, env=env)
        g(up, "tag", tag, env=env)
    fork = tmp_path / "fork.git"
    g(tmp_path, "init", "-q", "--bare", str(fork), env=env)
    sup = tmp_path / "sup"
    sup.mkdir()
    g(sup, "init", "-q", env=env)
    g(sup, "submodule", "add", "-q", str(up), "forks/tool", env=env)
    g(sup / "forks/tool", "checkout", "-q", "1.0", env=env)
    g(sup, "commit", "-qam", "add tool", env=env)
    env["PASSVAULT_REPO"] = str(sup)
    return env, sup, up, fork


def forks(env, *args):
    return run([FORKS, *args], env)


def test_status_lists_pin_and_remotes(world):
    env, sup, up, _ = world
    r = forks(env, "status")
    assert r.returncode == 0, r.stderr
    assert "tool" in r.stdout and "1.0" in r.stdout and str(up) in r.stdout


def test_use_fork_keeps_upstream_and_updates_gitmodules(world):
    env, sup, up, fork = world
    r = forks(env, "use-fork", "tool", str(fork))
    assert r.returncode == 0, r.stderr
    sub = sup / "forks/tool"
    assert g(sub, "remote", "get-url", "origin", env=env) == str(fork)
    assert g(sub, "remote", "get-url", "upstream", env=env) == str(up)
    assert g(sup, "config", "-f", ".gitmodules", "submodule.forks/tool.url", env=env) == str(fork)
    # idempotent
    assert forks(env, "use-fork", "tool", str(fork)).returncode == 0
    assert g(sub, "remote", "get-url", "upstream", env=env) == str(up)


def test_publish_pushes_pinned_commit_and_tags(world):
    env, sup, _, fork = world
    forks(env, "use-fork", "tool", str(fork))
    r = forks(env, "publish", "tool")
    assert r.returncode == 0, r.stderr
    head = g(sup / "forks/tool", "rev-parse", "HEAD", env=env)
    assert g(fork, "rev-parse", "refs/heads/passvault", env=env) == head
    assert g(fork, "rev-parse", "refs/tags/1.0^{commit}", env=env) == head


def test_publish_refuses_without_a_fork(world):
    env, *_ = world
    r = forks(env, "publish", "tool")
    assert r.returncode != 0 and "use-fork" in r.stderr


def test_pin_moves_to_upstream_ref_and_stages_it(world):
    env, sup, up, fork = world
    forks(env, "use-fork", "tool", str(fork))
    r = forks(env, "pin", "tool", "1.1")
    assert r.returncode == 0, r.stderr
    assert g(sup / "forks/tool", "rev-parse", "HEAD", env=env) == g(up, "rev-parse", "1.1^{commit}", env=env)
    assert "forks/tool" in g(sup, "diff", "--cached", "--name-only", env=env)


def test_unknown_fork_is_refused(world):
    env, *_ = world
    r = forks(env, "pin", "nope", "1.1")
    assert r.returncode != 0 and "no fork named nope" in r.stderr
