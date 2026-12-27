"""Thin wrapper over the `pass`, `gpg` and `git` CLIs.

No cryptography is implemented here: decryption goes through gpg-agent and
pinentry, exactly as with the `pass` command line.
"""

import os
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from .errors import GpgError, InvalidPath, NotFound
from .paths import validate_entry_path

FILE_EXTS = {".p12", ".pfx", ".jks", ".der", ".bin", ".zip", ".pdf", ".png", ".jpg"}
TIMEOUT = 120


@dataclass
class Item:
    path: str
    kind: str  # "entry" | "file"


def _first_line(data: bytes) -> str:
    text = data.decode("utf-8", "replace").strip()
    return text.splitlines()[0] if text else "command failed"


@dataclass
class SyncResult:
    ok: bool
    detail: str


@dataclass
class Commit:
    hash: str
    date: str  # ISO-8601
    message: str


def _git_env_noninteractive(env: dict[str, str]) -> dict[str, str]:
    env = {**env, "GIT_TERMINAL_PROMPT": "0"}
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    return env


class PassStore:
    def __init__(self, store_dir: Path):
        self.store_dir = Path(store_dir)
        self._lock = threading.Lock()

    # -- helpers -----------------------------------------------------------
    def _env(self) -> dict[str, str]:
        return {**os.environ, "PASSWORD_STORE_DIR": str(self.store_dir)}

    def _run(self, args: list[str], input: bytes | None = None) -> bytes:
        try:
            r = subprocess.run(args, input=input, capture_output=True, env=self._env(),
                               timeout=TIMEOUT, cwd=self.store_dir)
        except subprocess.TimeoutExpired as e:
            raise GpgError(f"{args[0]} timed out") from e
        if r.returncode != 0:
            msg = _first_line(r.stderr)
            if "is not in the password store" in msg:
                raise NotFound(msg)
            raise GpgError(msg)
        return r.stdout

    def _entry_file(self, path: str) -> Path:
        return self.store_dir / f"{path}.gpg"

    def _require(self, path: str) -> str:
        p = validate_entry_path(path)
        if not self._entry_file(p).is_file():
            raise NotFound(p)
        return p

    def _safe_target(self, path: str) -> Path:
        """Entry file for writing; refuse symlinks that would lead outside the store
        (a tampered sync remote could plant them)."""
        target = self._entry_file(path)
        root = self.store_dir.resolve()
        if target.is_symlink():
            raise InvalidPath(f"{path} is a symlink")
        d = target.parent
        while not d.exists():
            d = d.parent
        if d.resolve() != root and root not in d.resolve().parents:
            raise InvalidPath(f"{path} resolves outside the store")
        return target

    def _recipients(self, path: str) -> list[str]:
        d = self._entry_file(path).parent
        while True:
            gid = d / ".gpg-id"
            if gid.is_file():
                return [l.strip() for l in gid.read_text().splitlines()
                        if l.strip() and not l.lstrip().startswith("#")]
            if d == self.store_dir or self.store_dir not in d.parents:
                raise GpgError("no .gpg-id found")
            d = d.parent

    def _git_enabled(self) -> bool:
        return (self.store_dir / ".git").is_dir()

    # -- API ---------------------------------------------------------------
    def list(self) -> list[Item]:
        items = []
        for f in self.store_dir.rglob("*.gpg"):
            rel = f.relative_to(self.store_dir)
            if any(part.startswith(".") for part in rel.parts) or not f.is_file():
                continue
            path = str(rel)[: -len(".gpg")]
            kind = "file" if Path(path).suffix.lower() in FILE_EXTS else "entry"
            items.append(Item(path, kind))
        return sorted(items, key=lambda i: i.path)

    def read(self, path: str) -> str:
        p = self._require(path)
        return self._run(["pass", "show", "--", p]).decode("utf-8", "replace")

    def write(self, path: str, content: str) -> None:
        p = validate_entry_path(path)
        with self._lock:
            self._safe_target(p)
            self._run(["pass", "insert", "-m", "-f", "--", p], input=content.encode("utf-8"))

    def move(self, src: str, dst: str) -> None:
        s = self._require(src)
        d = validate_entry_path(dst)
        with self._lock:
            self._safe_target(d)
            self._run(["pass", "mv", "-f", "--", s, d])

    def delete(self, path: str) -> None:
        p = self._require(path)
        with self._lock:
            self._run(["pass", "rm", "-f", "--", p])

    def read_file(self, path: str) -> bytes:
        p = self._require(path)
        return self._run(["gpg", "--batch", "--quiet", "-d", str(self._entry_file(p))])

    def write_file(self, path: str, data: bytes) -> None:
        p = validate_entry_path(path)
        if Path(p).suffix.lower() not in FILE_EXTS:
            raise InvalidPath(f"file paths must end in one of {sorted(FILE_EXTS)}")
        with self._lock:
            target = self._safe_target(p)
            target.parent.mkdir(parents=True, exist_ok=True)
            args = ["gpg", "--batch", "--quiet", "--yes", "--compress-algo=none",
                    "--no-encrypt-to", "-e", "-o", str(target)]
            for r in self._recipients(p):
                args += ["-r", r]
            self._run(args, input=data)
            if self._git_enabled():
                self._run(["git", "add", "--", str(target)])
                self._run(["git", "commit", "-q", "-m", f"Add file {p} to store."])

    # -- git -----------------------------------------------------------------
    def sync(self) -> SyncResult:
        if not self._git_enabled():
            return SyncResult(False, "store is not a git repository")
        env = _git_env_noninteractive(self._env())

        def git(*args: str) -> subprocess.CompletedProcess:
            try:
                return subprocess.run(["git", "-C", str(self.store_dir), *args], capture_output=True,
                                      text=True, env=env, timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                return subprocess.CompletedProcess(args, 124, "", "git timed out")

        with self._lock:
            return self._sync_locked(git)

    def _sync_locked(self, git) -> SyncResult:
        """origin (the primary, e.g. the Pi) first, then every other remote (mirrors).

        Reachable remotes are fetched, the primary is rebased onto (merged when a
        local commit is already published on another remote, so nothing published is
        rewritten), mirrors are merged, and the result is pushed to every reachable
        remote. ok when at least one push succeeded, so either box may be down.
        """
        names = git("remote").stdout.split()
        if not names:
            return SyncResult(False, "no remote configured")
        remotes = (["origin"] if "origin" in names else []) + sorted(n for n in names if n != "origin")
        branch = git("symbolic-ref", "--short", "HEAD").stdout.strip()
        if not branch:
            return SyncResult(False, "not on a branch")

        reachable, with_branch, unreachable = [], [], []
        for r in remotes:
            probe = git("ls-remote", "--exit-code", "--heads", r, branch)
            if probe.returncode not in (0, 2):  # 2 = reachable, branch missing
                unreachable.append(f"{r} ({_first_line(probe.stderr.encode())})")
                continue
            reachable.append(r)
            if probe.returncode == 0:
                f = git("fetch", "-q", r, f"+refs/heads/{branch}:refs/remotes/{r}/{branch}")
                if f.returncode != 0:
                    reachable.remove(r)
                    unreachable.append(f"{r} ({_first_line(f.stderr.encode())})")
                    continue
                with_branch.append(r)
        if not reachable:
            return SyncResult(False, "cannot reach any remote: " + ", ".join(unreachable))

        conflict = ("the same entry changed on another device; "
                    "local changes kept, resolve with `pass git` and retry")
        for i, r in enumerate(with_branch):
            ref = f"{r}/{branch}"
            if git("merge-base", "--is-ancestor", ref, "HEAD").returncode == 0:
                continue  # nothing new there
            known = [o for o in remotes if o != r
                     and git("rev-parse", "-q", "--verify", f"refs/remotes/{o}/{branch}").returncode == 0]
            if i == 0 and self._unpublished_only(git, ref, branch, known):
                if git("rebase", "-q", ref).returncode != 0:
                    git("rebase", "--abort")
                    return SyncResult(False, f"conflict: {conflict}")
            elif git("merge", "-q", "--no-edit", ref).returncode != 0:
                git("merge", "--abort")
                return SyncResult(False, f"conflict with {r}: {conflict}")

        pushed, failed = [], []
        for r in reachable:
            args = ["push", "-q"] + (["-u"] if r == "origin" else []) + [r, branch]
            p = git(*args)
            if p.returncode == 0:
                pushed.append(f"{r}/{branch}")
            else:
                failed.append(f"{r} ({_first_line(p.stderr.encode())})")
        detail = ("synced with " + ", ".join(pushed)) if pushed else "nothing pushed"
        if unreachable:
            detail += "; unreachable: " + ", ".join(unreachable)
        if failed:
            detail += "; push failed: " + ", ".join(failed)
        return SyncResult(bool(pushed), detail)

    @staticmethod
    def _unpublished_only(git, ref: str, branch: str, others: list[str]) -> bool:
        """True when no local commit missing from `ref` is already on another remote.

        `others` are all remotes with a remote-tracking ref, reachable or not: a push
        updates that ref, so it remembers what was published even while the remote is down.
        """
        ahead = git("rev-list", "--count", "HEAD", f"^{ref}").stdout.strip()
        excl = [f"^{o}/{branch}" for o in others]
        local_only = git("rev-list", "--count", "HEAD", f"^{ref}", *excl).stdout.strip()
        return ahead == local_only

    def log(self, limit: int = 20) -> list[Commit]:
        if not self._git_enabled():
            return []
        out = self._run(["git", "log", f"-n{int(limit)}", "--format=%H%x1f%cI%x1f%s"])
        commits = []
        for line in out.decode("utf-8", "replace").splitlines():
            h, d, m = line.split("\x1f", 2)
            commits.append(Commit(h, d, m))
        return commits
