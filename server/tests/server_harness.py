"""Container harness: a systemd Debian container stands in for the Pi (and the VPS).

Nothing here touches the real Pi, VPS, ~/.ssh, ~/.gnupg or ~/.password-store.
"""
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
SERVER = TESTS.parent
REPO_ROOT = SERVER.parent
IMAGES = TESTS / "images"
HOST = "vault.test"
INTERNAL_CERT = "/etc/nginx/passvault-tls/fullchain.pem"
USERS = "/etc/nginx/passvault.htpasswd"

TEST_CONF = f"""VAULT_HOST={HOST}
HTTPS_PORT=8443
WG_NET=10.77.0.0/24
VPS_WG_IP=10.77.0.1
PI_WG_IP=10.77.0.2
WG_PORT=51820
VPS_PUBLIC=vps.test
REPO=password-store.git
GIT_ROOT=/srv/git
ACME_EMAIL=
"""

needs_podman = pytest.mark.skipif(shutil.which("podman") is None, reason="podman not installed")


def run(args, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    return subprocess.run(args, **kw)


def build_image(name: str, containerfile: str, debian: str) -> str:
    tag = f"localhost/passvault-test-{name}:{debian}"
    r = run(["podman", "build", "-q", "--build-arg", f"DEBIAN={debian}", "-t", tag,
             "-f", str(IMAGES / containerfile), str(IMAGES)], timeout=3600)
    assert r.returncode == 0, r.stderr
    return tag


@dataclass
class Box:
    cid: str
    tmp: Path

    def exec(self, *cmd, check=True, input=None, user=None):
        args = ["podman", "exec", "-i"] + (["-u", user] if user else []) + [self.cid, *cmd]
        r = run(args, input=input, timeout=600)
        if check:
            assert r.returncode == 0, f"{cmd}: {r.stdout}\n{r.stderr}"
        return r

    def sh(self, script, check=True, input=None):
        return self.exec("bash", "-c", script, check=check, input=input)

    def port(self, inner: int) -> int:
        out = run(["podman", "port", self.cid, f"{inner}/tcp"]).stdout.strip().splitlines()[0]
        return int(out.rsplit(":", 1)[1])

    def ip(self, network: str) -> str:
        fmt = "{{(index .NetworkSettings.Networks \"%s\").IPAddress}}" % network
        return run(["podman", "inspect", "-f", fmt, self.cid]).stdout.strip()

    def copy_out(self, inner: str, outer: Path) -> Path:
        r = run(["podman", "cp", f"{self.cid}:{inner}", str(outer)])
        assert r.returncode == 0, r.stderr
        return outer


def start_box(tag: str, tmp: Path, ports=(), network=None) -> Box:
    # SYS_ADMIN (inside the rootless user namespace) lets systemd apply the units'
    # sandboxing (ProtectSystem, PrivateDevices) as it would on a real host.
    args = ["podman", "run", "-d", "--systemd=always", "--cap-add", "SYS_ADMIN",
            "-v", f"{SERVER}:/opt/passvault/server:ro,Z"]
    for p in ports:
        args += ["-p", f"127.0.0.1::{p}"]
    if network:
        args += ["--network", network]
    r = run(args + [tag])
    assert r.returncode == 0, r.stderr
    box = Box(r.stdout.strip(), tmp)
    end = time.monotonic() + 60
    while time.monotonic() < end:
        state = box.exec("systemctl", "is-system-running", check=False).stdout.strip()
        if state in ("running", "degraded"):
            break
        time.sleep(0.5)
    box.exec("bash", "-c", f"cat > /etc/passvault-sync.conf <<'EOF'\n{TEST_CONF}EOF")
    return box


def stop_box(box: Box):
    run(["podman", "rm", "-f", "-t", "2", box.cid])


@pytest.fixture(scope="session")
def network():
    name = f"passvault-test-{os.getpid()}"
    run(["podman", "network", "create", name])
    yield name
    run(["podman", "network", "rm", "-f", name])


@pytest.fixture(scope="session", params=["bookworm", "trixie"])
def pi(request, tmp_path_factory, network):
    if shutil.which("podman") is None:
        pytest.skip("podman not installed")
    tag = build_image("pi", "pi.Containerfile", request.param)
    tmp = tmp_path_factory.mktemp(f"pi-{request.param}")
    box = start_box(tag, tmp, ports=(443, 80, 22), network=network)
    try:
        box.exec("/opt/passvault/server/install-pi.sh", "--config", "/etc/passvault-sync.conf",
                 "--tls", "internal")
        box.https_port, box.http_port, box.ssh_port = box.port(443), box.port(80), box.port(22)
        # --tls internal: a self-signed certificate, which is its own trust anchor.
        box.ca_file = box.copy_out(INTERNAL_CERT, tmp / "root.crt")
        box.debian = request.param
        yield box
    finally:
        stop_box(box)


@pytest.fixture(scope="session")
def vps(tmp_path_factory, network):
    """The VPS stand-in (one Debian version is enough: it only forwards TCP)."""
    if shutil.which("podman") is None:
        pytest.skip("podman not installed")
    build_image("pi", "pi.Containerfile", "trixie")
    tag = build_image("vps", "vps.Containerfile", "trixie")
    box = start_box(tag, tmp_path_factory.mktemp("vps"), ports=(8443,), network=network)
    try:
        yield box
    finally:
        stop_box(box)


def git_env(box: Box, port: int | None = None, home: Path | None = None) -> dict:
    """Env for host-side git talking to the container as https://vault.test:<port>."""
    port = port or box.https_port
    home = home or box.tmp / "home"
    home.mkdir(exist_ok=True)
    return {
        "PATH": os.environ["PATH"], "HOME": str(home),
        "GIT_SSL_CAINFO": str(box.ca_file), "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_COUNT": "4",
        "GIT_CONFIG_KEY_0": "http.curloptResolve", "GIT_CONFIG_VALUE_0": f"{HOST}:{port}:127.0.0.1",
        "GIT_CONFIG_KEY_1": "user.name", "GIT_CONFIG_VALUE_1": "t",
        "GIT_CONFIG_KEY_2": "user.email", "GIT_CONFIG_VALUE_2": "t@t.invalid",
        "GIT_CONFIG_KEY_3": "init.defaultBranch", "GIT_CONFIG_VALUE_3": "main",
    }


def add_http_user_raw(box: Box, name: str, password: str):
    """Write a users-file line directly (Task 2 adds the real script)."""
    h = box.exec("openssl", "passwd", "-6", "-stdin", input=password + "\n").stdout.strip()
    box.sh(f"grep -v '^{name}:' {USERS} > /tmp/u || true; "
           f"echo '{name}:{h}' >> /tmp/u; cat /tmp/u > {USERS}")
