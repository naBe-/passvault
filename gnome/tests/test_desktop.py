import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import GNOME_DIR, REPO

APPS = ".local/share/applications"
GNOME_FILE = "local.passvault.Passvault.desktop"


def install(repo: Path, home: Path) -> subprocess.CompletedProcess:
    return subprocess.run([str(repo / "scripts" / "install-desktop.sh")],
                          env={**os.environ, "HOME": str(home)}, capture_output=True, text=True)


def keys(path: Path) -> dict:
    return dict(l.split("=", 1) for l in path.read_text().splitlines() if "=" in l)


def validate(path: Path):
    if shutil.which("desktop-file-validate"):
        r = subprocess.run(["desktop-file-validate", str(path)], capture_output=True, text=True)
        problems = [l for l in r.stdout.splitlines() if ": error:" in l or ": warning:" in l]
        assert r.returncode == 0 and not problems, r.stdout + r.stderr


def test_install_writes_both(tmp_path):
    r = install(REPO, tmp_path)
    assert r.returncode == 0, r.stderr
    web, gnome = tmp_path / APPS / "passvault.desktop", tmp_path / APPS / GNOME_FILE
    for f in (web, gnome):
        validate(f)
    g = keys(gnome)
    assert g["Exec"] == f'"{REPO}/gnome/passvault-gnome"'
    assert g["StartupWMClass"] == "local.passvault.Passvault"
    assert g["Name"] == "Passvault" and g["Terminal"] == "false"
    assert g["Icon"] == f"{REPO}/gui/passvault/static/icon.svg"
    assert keys(web)["Name"] == "Passvault Web"


def test_install_handles_space_in_repo_path(tmp_path):
    repo = tmp_path / "my repo & co"
    (repo / "scripts").mkdir(parents=True)
    (repo / "gnome").mkdir()
    (repo / "gui").mkdir()
    shutil.copy(REPO / "scripts" / "install-desktop.sh", repo / "scripts")
    shutil.copy(REPO / "gnome" / f"{GNOME_FILE}.in", repo / "gnome")
    shutil.copy(REPO / "gui" / "passvault.desktop.in", repo / "gui")
    home = tmp_path / "home"
    r = install(repo, home)
    assert r.returncode == 0, r.stderr
    assert keys(home / APPS / GNOME_FILE)["Exec"] == f'"{repo}/gnome/passvault-gnome"'
    assert keys(home / APPS / "passvault.desktop")["Exec"] == f'"{repo}/gui/.venv/bin/passvault-gui"'
    for f in (home / APPS / GNOME_FILE, home / APPS / "passvault.desktop"):
        validate(f)


def test_install_refuses_unquotable_path(tmp_path):
    repo = tmp_path / 'bad"name'
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(REPO / "scripts" / "install-desktop.sh", repo / "scripts")
    r = install(repo, tmp_path / "home")
    assert r.returncode != 0 and "cannot be used" in r.stderr


# -- the GNOME app is an API client only --------------------------------------------
BACKEND_IMPORT = re.compile(r"^\s*(from|import)\s+passvault\b(?!_)", re.M)
SUBPROCESS = re.compile(r"^\s*(import\s+subprocess|from\s+subprocess\s+import)", re.M)


def violations(pkg: Path) -> list[str]:
    found = []
    for f in sorted(pkg.rglob("*.py")):
        text = f.read_text()
        if BACKEND_IMPORT.search(text):
            found.append(f"{f.name}: imports the backend package")
        if SUBPROCESS.search(text) and f.name != "launcher.py":
            found.append(f"{f.name}: uses subprocess")
    return found


def test_gnome_is_api_only():
    assert violations(GNOME_DIR / "passvault_gnome") == []


def test_api_only_checker_catches_planted_violations(tmp_path):
    (tmp_path / "ok.py").write_text("from passvault_gnome import x\nmsg = 'gpg_failed'\n")
    assert violations(tmp_path) == []
    (tmp_path / "bad.py").write_text("import subprocess\nfrom passvault.store import PassStore\n")
    assert violations(tmp_path) == ["bad.py: imports the backend package", "bad.py: uses subprocess"]
