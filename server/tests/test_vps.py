import configparser
import re
import subprocess

from server_harness import HOST, SERVER, TEST_CONF, git_env, run

CONF = "/etc/passvault-sync.conf"


def host_conf(tmp_path):
    f = tmp_path / "passvault-sync.conf"
    f.write_text(TEST_CONF)
    return f


def wg(tmp_path, end, out, peer=None):
    args = [str(SERVER / "wg-setup.sh"), end, "--config", str(host_conf(tmp_path)), "--out", str(out)]
    if peer:
        args += ["--peer-pubkey", peer]
    r = run(args)
    assert r.returncode == 0, r.stderr
    key = r.stdout.strip().splitlines()[-1]
    assert re.fullmatch(r"[A-Za-z0-9+/]{43}=", key), r.stdout
    return key


def ini(path):
    # wg-quick files repeat no section here, so configparser can read them.
    c = configparser.ConfigParser()
    c.optionxform = str
    c.read(path)
    return c


def test_vps_check_reports_busy_port(vps):
    vps.sh("systemctl stop passvault-forward.socket passvault-forward.service 2>/dev/null || true")
    # SO_REUSEADDR: the forward test may have left TIME_WAIT connections on 8443.
    listener = ("import socket,time; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); "
                "s.bind(('', 8443)); s.listen(); time.sleep(3600)")
    vps.exec("systemd-run", "-q", "--unit", "passvault-test-busy", "python3", "-c", listener)
    vps.sh("for i in $(seq 50); do ss -ltnH '( sport = :8443 )' | grep -q . && break; sleep 0.1; done")
    try:
        r = vps.exec("/opt/passvault/server/vps-check.sh", "--config", CONF, check=False)
        assert r.returncode == 1, r.stdout + r.stderr
        assert "8443" in r.stdout and "taken" in r.stdout
        assert "proxy: caddy" in r.stdout  # the image's packaged Caddy on :80
    finally:
        vps.sh("systemctl stop passvault-test-busy; "
               "systemctl start passvault-forward.socket 2>/dev/null || true")


def test_vps_check_free_ports(vps):
    r = vps.exec("/opt/passvault/server/vps-check.sh", "--config", CONF, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert re.search(r"8443/tcp: (free|used by passvault)", r.stdout), r.stdout
    assert "51820/udp: free" in r.stdout


def test_vps_check_is_read_only(vps):
    snap = "find /etc -xdev -type f -print0 | sort -z | xargs -0 sha256sum; find /etc -xdev | sort"
    before = vps.sh(snap).stdout
    vps.exec("/opt/passvault/server/vps-check.sh", "--config", CONF, check=False)
    assert vps.sh(snap).stdout == before


def test_wg_configs_render(tmp_path):
    v, p = tmp_path / "v", tmp_path / "p"
    vkey = wg(tmp_path, "vps", v)
    pkey = wg(tmp_path, "pi", p)
    assert "PEER_PUBLIC_KEY" in (v / "wg-passvault.conf").read_text()
    assert wg(tmp_path, "vps", v, peer=pkey) == vkey
    assert wg(tmp_path, "pi", p, peer=vkey) == pkey

    vc, pc = ini(v / "wg-passvault.conf"), ini(p / "wg-passvault.conf")
    assert vc["Interface"]["Address"] == "10.77.0.1/24"
    assert vc["Interface"]["ListenPort"] == "51820"
    assert vc["Peer"]["PublicKey"] == pkey
    assert vc["Peer"]["AllowedIPs"] == "10.77.0.2/32"
    assert "Endpoint" not in vc["Peer"]
    assert pc["Interface"]["Address"] == "10.77.0.2/24"
    assert "ListenPort" not in pc["Interface"]
    assert pc["Peer"]["PublicKey"] == vkey
    assert pc["Peer"]["Endpoint"] == "vps.test:51820"
    assert pc["Peer"]["AllowedIPs"] == "10.77.0.1/32"
    assert pc["Peer"]["PersistentKeepalive"] == "25"
    for d, key in ((v, vkey), (p, pkey)):
        k = d / "wg-passvault.key"
        assert oct(k.stat().st_mode & 0o777) == "0o600"
        assert oct((d / "wg-passvault.conf").stat().st_mode & 0o777) == "0o600"
        assert subprocess.run(["wg", "pubkey"], input=k.read_bytes(), capture_output=True).stdout.decode().strip() == key
        # The key sits in the (0600) config itself, so the interface has it before it comes up:
        # with PostUp the first keepalive after a reboot could be lost on older kernels.
        conf = ini(d / "wg-passvault.conf")
        assert conf["Interface"]["PrivateKey"] == k.read_text().strip()
        assert "PostUp" not in conf["Interface"]


def test_wg_never_overwrites_key(tmp_path):
    out = tmp_path / "v"
    k1 = wg(tmp_path, "vps", out)
    before = (out / "wg-passvault.key").read_bytes()
    k2 = wg(tmp_path, "vps", out, peer="x" * 43 + "=")
    assert k1 == k2 and (out / "wg-passvault.key").read_bytes() == before


def test_wg_rejects_bad_peer_key(tmp_path):
    r = run([str(SERVER / "wg-setup.sh"), "pi", "--config", str(host_conf(tmp_path)),
             "--out", str(tmp_path / "p"), "--peer-pubkey", "not a key\nPostUp = rm -rf /"])
    assert r.returncode != 0
    assert not (tmp_path / "p" / "wg-passvault.conf").exists() or \
        "rm -rf" not in (tmp_path / "p" / "wg-passvault.conf").read_text()


def test_wg_units_enabled(pi, tmp_path):
    vkey = wg(tmp_path, "vps", tmp_path / "v")
    r = pi.exec("/opt/passvault/server/wg-setup.sh", "pi", "--config", CONF, "--peer-pubkey", vkey, check=False)
    # Bringing the interface up fails in rootless podman (no WireGuard); enabling must not.
    assert pi.exec("systemctl", "is-enabled", "wg-quick@wg-passvault", check=False).stdout.strip() == "enabled", \
        r.stdout + r.stderr
    assert pi.exec("stat", "-c", "%a", "/etc/wireguard/wg-passvault.key").stdout.strip() == "600"


def test_forward_reaches_pi_tls(pi, vps, network):
    pi_ip = pi.ip(network)
    vps.sh(f"sed -i 's/^PI_WG_IP=.*/PI_WG_IP={pi_ip}/' {CONF}")
    r = vps.exec("/opt/passvault/server/install-vps-forward.sh", "--config", CONF, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"http://{pi_ip}:80" in r.stdout  # the port-80 snippet for the detected proxy
    assert vps.exec("systemctl", "is-enabled", "passvault-forward.socket").stdout.strip() == "enabled"
    pi.exec("/opt/passvault/server/add-http-user.sh", "--password-stdin", "fwd", input="fwd-pass-123\n")
    port = vps.port(8443)
    env = git_env(pi, port=port)
    # The Pi's self-signed certificate verifies it, so TLS went through the VPS untouched.
    r = run(["git", "ls-remote", f"https://fwd:fwd-pass-123@{HOST}:{port}/password-store.git"], env=env)
    assert r.returncode == 0, r.stderr
    cert = run(["bash", "-c", f"openssl s_client -connect 127.0.0.1:{port} -servername {HOST} </dev/null "
                "2>/dev/null | openssl x509 -noout -issuer"]).stdout
    assert "passvault internal" in cert, cert
    # Running it again changes nothing and still works.
    assert vps.exec("/opt/passvault/server/install-vps-forward.sh", "--config", CONF, check=False).returncode == 0


def snippet(tmp_path, proxy):
    r = run([str(SERVER / "install-vps-forward.sh"), "--config", str(host_conf(tmp_path)),
             "--print-snippet", proxy])
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_port80_snippets(tmp_path, vps):
    for proxy in ("nginx", "caddy", "traefik"):
        text = snippet(tmp_path, proxy)
        assert HOST in text and "http://10.77.0.2:80" in text, (proxy, text)
    conf = tmp_path / "snippet.conf"
    conf.write_text(snippet(tmp_path, "nginx"))
    (tmp_path / "nginx.conf").write_text("events {}\nhttp { include /etc/nginx/passvault.conf; }\n")
    r = run(["podman", "run", "--rm", "-v", f"{conf}:/etc/nginx/passvault.conf:ro,Z",
             "-v", f"{tmp_path / 'nginx.conf'}:/etc/nginx/nginx.conf:ro,Z",
             "docker.io/library/nginx:stable-alpine", "nginx", "-t"])
    assert r.returncode == 0, r.stderr
    vps.exec("bash", "-c", "cat > /tmp/p80.caddy", input=snippet(tmp_path, "caddy"))
    r = vps.exec("caddy", "adapt", "--config", "/tmp/p80.caddy", "--adapter", "caddyfile", check=False)
    assert r.returncode == 0, r.stderr


def test_forward_service_never_edits_proxy(vps):
    snap = "find /etc/caddy /etc/nginx /etc/traefik -type f -print0 2>/dev/null | sort -z | xargs -0 -r sha256sum"
    before = vps.sh(snap).stdout
    vps.exec("/opt/passvault/server/install-vps-forward.sh", "--config", CONF, check=False)
    assert vps.sh(snap).stdout == before
