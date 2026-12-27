import os

from passvault.importer.scan import MAX_BYTES, scan_dir

PEM = "-----BEGIN RSA PRIVATE KEY-----\nAAAA\n-----END RSA PRIVATE KEY-----\n"
KUBE = "apiVersion: v1\nkind: Config\nclusters: []\n"


def build(root):
    files = {
        "hetzner_api_token": "tok\n",
        "viva_pwd": "pw\n",
        "nebius/private.pem": PEM,
        "obs/nonprod.kubeconfig": KUBE,
        "cluster.yaml": KUBE,             # yaml, but a kubeconfig: promoted
        "stack.yml": "services: {}\n",     # ordinary yaml: project
        "app.py": "print(1)\n",
        "README.md": "# x\n",
        "Dockerfile": "FROM x\n",
        "requirements.txt": "fastapi\n",
        ".env": "A=1\nB=2\n",              # hidden file: still a candidate
        ".env.example": "A=\nB=\n",
        "node_modules/pkg/token": "x\n",  # pruned folder
        ".git/config": "x\n",              # pruned hidden folder
        "empty": "",
        "crlf_pwd": "pw\r\n",
    }
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode())
    (root / "archive.zip").write_bytes(b"PK\x03\x04")
    (root / "blob").write_bytes(b"\x00\x01binary")
    (root / "latin1").write_bytes(b"caf\xe9\n")
    (root / "big").write_bytes(b"a" * (MAX_BYTES + 1))
    os.symlink(root / "viva_pwd", root / "link_pwd")


def by_rel(items):
    return {i.rel: i for i in items}


def test_scan_classifies_and_skips(tmp_path):
    build(tmp_path)
    cands, skipped = scan_dir(tmp_path)
    c = by_rel(cands)
    assert c["hetzner_api_token"].kind == "token"
    assert c["viva_pwd"].kind == "password"
    assert c["nebius/private.pem"].kind == "pem"
    assert c["obs/nonprod.kubeconfig"].kind == "kubeconfig"
    assert c["cluster.yaml"].kind == "kubeconfig"
    assert c[".env"].kind == "env"
    for rel in ("stack.yml", "app.py", "README.md", "Dockerfile", "requirements.txt", ".env.example"):
        assert c[rel].kind == "project", rel
    assert not any(r.startswith(("node_modules", ".git/")) for r in c)
    s = {i.rel: i.reason for i in skipped}
    assert s["archive.zip"] == "binary" and s["blob"] == "binary" and s["latin1"] == "binary"
    assert s["big"] == "too large" and s["empty"] == "empty" and s["link_pwd"] == "symlink"
    assert s["node_modules"] == "folder skipped" and s[".git"] == "folder skipped"


def test_scan_keeps_exact_bytes_and_hash(tmp_path):
    build(tmp_path)
    c = by_rel(scan_dir(tmp_path)[0])
    f = c["crlf_pwd"]
    assert f.text == "pw\r\n" and f.abspath == tmp_path / "crlf_pwd"
    import hashlib
    assert f.sha256 == hashlib.sha256(b"pw\r\n").hexdigest()


def test_scan_is_sorted_and_capped(tmp_path):
    for i in range(5):
        (tmp_path / f"t{i}_token").write_text("x\n")
    cands, skipped = scan_dir(tmp_path, max_files=3)
    assert [c.rel for c in cands] == ["t0_token", "t1_token", "t2_token"]
    assert any(s.reason == "limit reached" for s in skipped)


def test_infra_and_unit_files_are_project_but_tfvars_is_asked(tmp_path):
    for rel in ("main.tf", "node.yaml.tftpl", "nginx.conf.template", "agent.service", "dhcp.network",
                "policy.rego", "openssl.cnf", ".helmignore", "terraform.tfvars", "deploy.yaml"):
        (tmp_path / rel).write_text("apiVersion: apps/v1\nkind: Deployment\n" if rel == "deploy.yaml" else "x = 1\ny = 2\n")
    c = by_rel(scan_dir(tmp_path)[0])
    for rel in c:
        assert c[rel].kind == ("unknown" if rel == "terraform.tfvars" else "project"), rel
