import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from passvault import server
from passvault.api import create_app
from passvault.store import PassStore

STATIC_DIR = Path(server.__file__).parent / "static"
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def client(store):
    app = create_app(PassStore(store), token="T", port=8123, static_dir=STATIC_DIR)
    return TestClient(app, base_url="http://127.0.0.1:8123", headers={"Authorization": "Bearer T"})


def test_server_uses_static_dir():
    assert server.STATIC_DIR.is_dir()


def test_index_served_with_csp(client):
    r = client.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert r.headers["content-security-policy"] == "default-src 'self'"


def test_install_desktop(tmp_path):
    env = {**os.environ, "HOME": str(tmp_path)}
    subprocess.run([str(REPO / "scripts" / "install-desktop.sh")], env=env, check=True)
    f = tmp_path / ".local/share/applications/passvault.desktop"
    text = f.read_text()
    exec_line = next(l for l in text.splitlines() if l.startswith("Exec="))
    assert exec_line.startswith('Exec="') and exec_line.endswith('/gui/.venv/bin/passvault-gui"')
    assert "Name=Passvault Web" in text and "Terminal=false" in text
    if shutil.which("desktop-file-validate"):
        subprocess.run(["desktop-file-validate", str(f)], check=True)


# -- static compliance -------------------------------------------------------
import re

SVG_NS = "http://www.w3.org/2000/svg"


def compliance_problems(root: Path) -> list[str]:
    problems = []
    for f in sorted(root.rglob("*")):
        if not f.is_file():
            continue
        text = f.read_text(errors="replace")
        rel = f.relative_to(root)
        for url in re.findall(r"https?://[^\s\"'<>)]+", text):
            if url != SVG_NS:
                problems.append(f"{rel}: external url {url}")
        if f.suffix == ".html":
            for m in re.finditer(r"<script\b[^>]*>", text, re.I):
                if "src=" not in m.group(0):
                    problems.append(f"{rel}: inline <script>")
            if re.search(r"\sstyle\s*=", text, re.I):
                problems.append(f"{rel}: style= attribute")
            if re.search(r"<style\b", text, re.I):
                problems.append(f"{rel}: <style> block")
            if re.search(r"\son[a-z]+\s*=", text, re.I):
                problems.append(f"{rel}: on*= handler attribute")
        if f.suffix == ".js":
            for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
                         "localStorage", "sessionStorage", "indexedDB", "eval("):
                if word in text:
                    problems.append(f"{rel}: uses {word}")
    return problems


def test_checker_detects_violations(tmp_path):
    (tmp_path / "index.html").write_text('<script>alert(1)</script><p style="x" onclick="y">')
    (tmp_path / "a.js").write_text('x.innerHTML = d; localStorage.k = 1; fetch("https://cdn.example/x")')
    found = "\n".join(compliance_problems(tmp_path))
    for expected in ("inline <script>", "style= attribute", "on*= handler", "innerHTML",
                     "localStorage", "external url https://cdn.example/x"):
        assert expected in found


def test_static_files_compliant():
    assert compliance_problems(STATIC_DIR) == []


def test_all_js_modules_served(client):
    files = sorted((STATIC_DIR / "js").glob("*.js"))
    assert {f.name for f in files} >= {"api.js", "app.js", "tree.js", "forms.js", "clipboard.js"}
    for f in files + [STATIC_DIR / "css" / "app.css", STATIC_DIR / "icon.svg"]:
        r = client.get("/" + str(f.relative_to(STATIC_DIR)))
        assert r.status_code == 200, f
    r = client.get("/js/app.js")
    assert "javascript" in r.headers["content-type"]
