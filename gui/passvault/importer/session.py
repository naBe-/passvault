"""One import run: proposals, the reviewed commit, verification and shredding.

The client names candidates by id only; source files are the ones found at
scan time, and a source is shredded only when all its entries were written
and read back identical, and the file still has the bytes that were imported.
"""

import hashlib
import secrets
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

from ..errors import GpgError, InvalidPath, NotFound
from ..paths import validate_entry_path
from ..store import PassStore
from .chrome import chrome_content, chrome_path, parse_chrome_csv
from .classify import _segment, propose_path, render, render_accounts
from .scan import scan_dir

TYPES = ("login", "token", "note", "key", "env", "config")
IMPORT_KINDS = {"token", "password", "labelled", "multi", "env", "pem", "kubeconfig", "chrome"}
PREVIEW_CHARS = 2000
SKIP_REASONS = {"project": "project file", "unknown": "not recognised", "config": "not recognised"}


class ImportRejected(ValueError):
    def __init__(self, problems: list[dict]):
        super().__init__("import rejected")
        self.problems = problems


@dataclass
class _Cand:
    id: str
    source: str
    name: str
    kind: str
    type: str
    path: str
    text: str
    action: str = "import"
    reason: str = ""
    exists: bool = False
    type_locked: bool = False
    accounts: list[tuple[str, str]] = field(default_factory=list)  # (default path, content)
    file: Path | None = None
    sha256: str | None = None


def _sha(p: Path) -> str | None:
    try:
        if p.is_symlink() or not p.is_file():
            return None
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return None


def _unique(path: str, taken: set[str]) -> str:
    out, n = path, 2
    while out in taken:
        out, n = f"{path}-{n}", n + 1
    taken.add(out)
    return out


class ImportSession:
    def __init__(self, store: PassStore, source: str, cands: list[_Cand],
                 csv_file: Path | None = None, csv_sha: str | None = None, skipped=None):
        self.id = secrets.token_urlsafe(16)
        self.store = store
        self.source = source  # "folder" | "chrome"
        self.cands = {c.id: c for c in cands}
        self.order = [c.id for c in cands]
        self.csv_file, self.csv_sha = csv_file, csv_sha
        self.skipped = skipped or []
        self.verified: set[str] = set()
        self.failures = 0
        self._lock = threading.Lock()
        existing = {i.path for i in store.list()}
        for c in cands:
            c.exists = c.path in existing
            if c.action == "import" and c.exists:
                c.action, c.reason = "skip", "exists in vault"

    # -- constructors --------------------------------------------------------------
    @classmethod
    def from_folder(cls, store: PassStore, root: Path) -> "ImportSession":
        root = Path(root)
        files, skipped = scan_dir(root)
        taken: set[str] = set()
        cands = []
        for i, f in enumerate(files):
            path = _unique(propose_path(root.name, f.rel), taken)
            name = Path(f.rel).name
            c = _Cand(f"f{i}", f.rel, name, f.kind, f.type, path, f.text, file=f.abspath, sha256=f.sha256)
            if f.kind not in IMPORT_KINDS:
                c.action, c.reason = "skip", SKIP_REASONS.get(f.kind, "not recognised")
            if f.kind == "multi":
                c.accounts = [(_unique(f"{path}/{_segment(n)}", taken), content)
                              for n, content in render_accounts(f.text, name)]
            cands.append(c)
        return cls(store, "folder", cands, skipped=[{"source": s.rel, "reason": s.reason} for s in skipped])

    @classmethod
    def from_chrome(cls, store: PassStore, csv_file: Path) -> "ImportSession":
        data = Path(csv_file).read_bytes()
        rows = parse_chrome_csv(data.decode("utf-8"))
        taken: dict[str, str] = {}  # path -> password
        cands = []
        for i, r in enumerate(rows):
            content, path = chrome_content(r), chrome_path(r)
            c = _Cand(f"r{i}", f"row {i + 2}: {r.name or r.url}", "", "chrome", "login", path, content,
                      type_locked=True)
            # Chrome lists one login once per URL it was saved on: same site, user and
            # password is the same credential.
            if taken.get(path) == r.password:
                c.action, c.reason = "skip", "duplicate"
            else:
                c.path = _unique(path, set(taken))
                taken[c.path] = r.password
            cands.append(c)
        return cls(store, "chrome", cands, csv_file=Path(csv_file), csv_sha=hashlib.sha256(data).hexdigest())

    # -- views ---------------------------------------------------------------------
    def public(self) -> dict:
        out = []
        for cid in self.order:
            c = self.cands[cid]
            preview = "" if c.kind == "project" else c.text[:PREVIEW_CHARS]
            out.append({"id": c.id, "source": c.source, "kind": c.kind, "type": c.type, "path": c.path,
                        "action": c.action, "reason": c.reason, "exists": c.exists,
                        "type_locked": c.type_locked, "preview": preview,
                        "accounts": [{"path": p, "preview": t} for p, t in c.accounts]})
        return {"session": self.id, "source": self.source, "candidates": out, "skipped": self.skipped}

    # -- commit --------------------------------------------------------------------
    def _plan(self, items: list[dict]) -> list[tuple[str, list[tuple[str, str]]]]:
        problems: list[dict] = []
        seen_ids: set[str] = set()
        seen_paths: set[str] = set()
        existing = {i.path for i in self.store.list()}
        plan = []
        for it in items:
            cid = it.get("id")
            c = self.cands.get(cid)

            def bad(problem: str, path: str | None = None):
                problems.append({"id": cid, "path": path, "problem": problem})

            if c is None:
                bad("unknown id")
                continue
            if cid in seen_ids:
                bad("duplicate id")
                continue
            seen_ids.add(cid)
            etype = it.get("type")
            if etype not in TYPES or (c.type_locked and etype != c.type):
                bad("invalid type")
                continue
            if it.get("split"):
                if not c.accounts:
                    bad("cannot split")
                    continue
                paths = list(it.get("account_paths") or [])
                if len(paths) != len(c.accounts):
                    bad("account paths do not match")
                    continue
                targets = list(zip(paths, [t for _, t in c.accounts]))
            else:
                content = c.text if c.kind == "chrome" else render(c.text, etype, c.name)
                targets = [(it.get("path", ""), content)]
            checked = []
            for path, content in targets:
                try:
                    p = validate_entry_path(path)
                except InvalidPath:
                    bad("invalid path", path)
                    continue
                if p in seen_paths:
                    bad("duplicate path", p)
                    continue
                seen_paths.add(p)
                if p in existing and not it.get("overwrite"):
                    bad("exists", p)
                    continue
                checked.append((p, content))
            plan.append((cid, checked))
        if problems:
            raise ImportRejected(problems)
        return plan

    def commit(self, items: list[dict]) -> list[dict]:
        with self._lock:
            plan = self._plan(items)
            results = []
            for cid, targets in plan:
                all_ok = True
                for path, content in targets:
                    try:
                        self.store.write(path, content)
                        ok = self.store.read(path) == content
                        error = None if ok else "verification failed"
                    except (GpgError, InvalidPath, NotFound) as e:
                        ok, error = False, str(e) or type(e).__name__
                    all_ok &= ok
                    results.append({"id": cid, "path": path, "ok": ok, "error": error})
                if all_ok:
                    self.verified.add(cid)
                else:
                    self.verified.discard(cid)
                    self.failures += 1
            return results

    # -- shred ---------------------------------------------------------------------
    def shred(self, ids: list[str]) -> dict:
        shredded, failed = [], []
        with self._lock:
            for sid in ids:
                if self.source == "chrome" and sid == "csv":
                    ok = bool(self.verified) and self.failures == 0
                    target, sha = self.csv_file, self.csv_sha
                elif self.source == "folder" and sid in self.cands:
                    ok = sid in self.verified
                    target, sha = self.cands[sid].file, self.cands[sid].sha256
                else:
                    failed.append({"id": sid, "error": "unknown id"})
                    continue
                if not ok:
                    failed.append({"id": sid, "error": "not verified"})
                    continue
                if _sha(target) != sha:
                    failed.append({"id": sid, "error": "changed since the scan"})
                    continue
                r = subprocess.run(["shred", "-u", "--", str(target)], capture_output=True, text=True)
                if r.returncode != 0:
                    failed.append({"id": sid, "error": (r.stderr.strip().splitlines() or ["shred failed"])[0]})
                else:
                    shredded.append(sid)
        return {"shredded": shredded, "failed": failed}
