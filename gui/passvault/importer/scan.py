"""Walk a folder of loose credential files and classify each candidate.

Heavy or tool folders are pruned, binaries, symlinks and large files are
listed as skipped, and project files (code, docs, build files) are kept as
candidates of kind "project" that are not selected by default.
"""

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .classify import Account, classify

MAX_BYTES = 256 * 1024
MAX_FILES = 5000

PRUNE_DIRS = {"node_modules", "venv", "__pycache__", "site-packages", "dist", "build", "target", "vendor"}
BINARY_EXTS = {
    ".zip", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".tar", ".rar", ".png", ".jpg", ".jpeg", ".gif",
    ".ico", ".pbm", ".bmp", ".webp", ".pdf", ".xopp", ".whl", ".so", ".o", ".a", ".pyc", ".jar",
    ".class", ".exe", ".bin", ".mp3", ".mp4", ".woff", ".woff2", ".ttf", ".otf", ".db", ".sqlite",
    ".p12", ".pfx", ".jks", ".der", ".kdbx",
}
PROJECT_EXTS = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".c", ".h",
    ".cc", ".cpp", ".hpp", ".rb", ".php", ".pl", ".lua", ".sh", ".bash", ".zsh", ".ps1", ".md",
    ".rst", ".adoc", ".html", ".htm", ".css", ".scss", ".svg", ".xml", ".sql", ".hcl", ".j2",
    ".tpl", ".ipynb", ".jsonl", ".csv", ".lock", ".mod", ".sum", ".gradle", ".log", ".example",
    ".sample", ".dist", ".txt", ".json", ".yml", ".yaml", ".conf", ".cfg", ".ini", ".toml",
    ".tf", ".tftpl", ".template", ".service", ".network", ".timer", ".socket", ".rego", ".cnf",
}
# Data formats that can hold a key or a kubeconfig: promoted when they do.
SNIFF_EXTS = {".txt", ".json", ".yml", ".yaml", ".conf", ".cfg", ".ini", ".toml"}
PROJECT_NAMES = re.compile(
    r"^(dockerfile|makefile|license.*|licence.*|readme.*|changelog.*|claude\.md|agents\.md|"
    r"\.\w*ignore|\.gitattributes|\.editorconfig|.*requirements.*|docker-compose.*|"
    r"pipfile.*|package(-lock)?\.json|tsconfig\.json|go\.(mod|sum)|cargo\.(toml|lock)|"
    r"pyproject\.toml|setup\.(py|cfg))$")


@dataclass
class ScanFile:
    rel: str
    abspath: Path
    text: str
    sha256: str
    kind: str
    type: str
    accounts: list[Account] = field(default_factory=list)


@dataclass
class Skipped:
    rel: str
    reason: str


def _is_project(name: str) -> bool:
    n = name.lower()
    return bool(PROJECT_NAMES.match(n)) or Path(n).suffix in PROJECT_EXTS


def scan_dir(root: Path, max_files: int = MAX_FILES) -> tuple[list[ScanFile], list[Skipped]]:
    root = Path(root)
    cands: list[ScanFile] = []
    skipped: list[Skipped] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        d = Path(dirpath)
        keep = []
        for name in sorted(dirnames):
            rel = (d / name).relative_to(root).as_posix()
            if name.startswith(".") or name in PRUNE_DIRS or name.endswith(".egg-info") or (d / name).is_symlink():
                skipped.append(Skipped(rel, "folder skipped"))
            else:
                keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            p = d / name
            rel = p.relative_to(root).as_posix()
            if len(cands) >= max_files:
                skipped.append(Skipped(rel, "limit reached"))
                return sorted(cands, key=lambda c: c.rel), skipped
            if p.is_symlink():
                skipped.append(Skipped(rel, "symlink"))
                continue
            if not p.is_file():
                continue
            if Path(name.lower()).suffix in BINARY_EXTS:
                skipped.append(Skipped(rel, "binary"))
                continue
            try:
                size = p.stat().st_size
                if size > MAX_BYTES:
                    skipped.append(Skipped(rel, "too large"))
                    continue
                data = p.read_bytes()
            except OSError:
                skipped.append(Skipped(rel, "unreadable"))
                continue
            if not data.strip():
                skipped.append(Skipped(rel, "empty"))
                continue
            try:
                if b"\x00" in data:
                    raise UnicodeDecodeError("utf-8", data, 0, 1, "nul byte")
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                skipped.append(Skipped(rel, "binary"))
                continue
            prop = classify(name, text)
            if _is_project(name):
                sniffable = Path(name.lower()).suffix in SNIFF_EXTS and not PROJECT_NAMES.match(name.lower())
                if not (sniffable and prop.kind in ("pem", "kubeconfig")):
                    prop.kind, prop.type, prop.accounts = "project", "note", []
            cands.append(ScanFile(rel, p, text, hashlib.sha256(data).hexdigest(),
                                  prop.kind, prop.type, prop.accounts))
    return sorted(cands, key=lambda c: c.rel), skipped
