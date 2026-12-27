import base64
import hashlib
import json
import stat
import subprocess
import zipfile
from pathlib import Path

from browser_harness import REPO_ROOT, SCRIPTS, benv, log, run  # noqa: F401

BUILD = str(SCRIPTS / "build-browserpass.sh")


def build(env, out, *extra):
    return run([BUILD, "--out", str(out), *extra], env)


def ids(out):
    return dict(l.split("=", 1) for l in (out / "ids.env").read_text().split())


def test_build_outputs_and_ids(benv, tmp_path):
    out = tmp_path / "out"
    r = build(benv, out)
    assert r.returncode == 0, r.stderr
    assert (out / "browserpass-native").is_file()
    assert (out / "browserpass.crx").read_text() == "crx\n"
    i = ids(out)
    # Chrome id = first 32 hex of sha256(DER public key), mapped 0-f -> a-p; the manifest carries that key.
    man = json.loads((out / "chromium/manifest.json").read_text())
    der = base64.b64decode(man["key"])
    expect = "".join(chr(ord("a") + int(c, 16)) for c in hashlib.sha256(der).hexdigest()[:32])
    assert i["CHROME_EXTENSION_ID"] == expect
    assert i["EXTENSION_VERSION"] == json.loads(
        (REPO_ROOT / "forks/browserpass-extension/src/package.json").read_text())["version"]
    ff = json.loads((out / "firefox/manifest.json").read_text())
    assert ff["browser_specific_settings"]["gecko"]["id"] == i["FIREFOX_EXTENSION_ID"]
    assert i["FIREFOX_EXTENSION_ID"].startswith("{") and i["FIREFOX_EXTENSION_ID"] != "browserpass@maximbaz.com"
    with zipfile.ZipFile(out / "browserpass-firefox-unsigned.xpi") as z:
        assert "manifest.json" in z.namelist()


def test_signing_material_is_private_and_reused(benv, tmp_path):
    out = tmp_path / "out"
    assert build(benv, out).returncode == 0
    first = ids(out)
    cfg = Path(benv["HOME"]) / ".config/passvault/browserpass"
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o700
    for f in ("chrome-key.pem", "firefox-id"):
        assert stat.S_IMODE((cfg / f).stat().st_mode) == 0o600
    assert build(benv, out).returncode == 0
    assert ids(out) == first


def test_fork_sources_stay_clean(benv, tmp_path):
    assert build(benv, tmp_path / "out").returncode == 0
    for sub in ("browserpass-extension", "browserpass-native"):
        st = subprocess.run(["git", "-C", str(REPO_ROOT / "forks" / sub), "status", "--porcelain"],
                            capture_output=True, text=True).stdout
        assert st == "", sub


def test_chrome_packs_in_a_throwaway_profile(benv, tmp_path):
    assert build(benv, tmp_path / "out").returncode == 0
    line = next(l for l in log(benv).splitlines() if l.startswith("chrome "))
    assert "--user-data-dir=" in line and "--pack-extension-key=" in line
    assert str(Path(benv["HOME"]) / ".config/google-chrome") not in line


def test_sign_firefox_needs_amo_credentials(benv, tmp_path):
    r = build(benv, tmp_path / "out", "--sign-firefox")
    assert r.returncode != 0 and "AMO_JWT_ISSUER" in r.stderr


def test_sign_firefox_uses_unlisted_channel(benv, tmp_path):
    out = tmp_path / "out"
    env = {**benv, "AMO_JWT_ISSUER": "user:1", "AMO_JWT_SECRET": "s3"}
    r = build(env, out, "--sign-firefox")
    assert r.returncode == 0, r.stderr
    line = next(l for l in log(env).splitlines() if l.startswith("npx "))
    assert "web-ext" in line and "sign" in line and "--channel unlisted" in line
    assert "s3" not in line  # the secret goes through the environment, not argv
    assert (out / "browserpass-firefox.xpi").read_text() == "signed\n"
    assert "s3" not in (out / "ids.env").read_text()
