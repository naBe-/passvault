import json
import os
from pathlib import Path

import pytest

from browser_harness import SCRIPTS, benv, log, run  # noqa: F401

INSTALL = str(SCRIPTS / "install-browserpass.sh")
CID = "abcdefghijklmnopabcdefghijklmnop"
FID = "{11111111-2222-3333-4444-555555555555}"


@pytest.fixture
def built(tmp_path):
    out = tmp_path / "built"
    out.mkdir()
    (out / "browserpass-native").write_text("#!/bin/sh\n")
    (out / "browserpass-native").chmod(0o755)
    (out / "browserpass.crx").write_text("crx")
    (out / "chromium").mkdir()
    (out / "ids.env").write_text(f"CHROME_EXTENSION_ID={CID}\nFIREFOX_EXTENSION_ID={FID}\nEXTENSION_VERSION=3.13.0\n")
    return out


@pytest.fixture
def ienv(benv, tmp_path):
    fake_ff = Path(benv["PATH"].split(":")[0]) / "firefox"
    fake_ff.write_text('#!/bin/sh\necho "firefox $*" >> "$FAKE_LOG"\n')
    fake_ff.chmod(0o755)
    fake_sudo = Path(benv["PATH"].split(":")[0]) / "sudo"
    fake_sudo.write_text('#!/bin/sh\necho "sudo $*" >> "$FAKE_LOG"\nexit 1\n')
    fake_sudo.chmod(0o755)
    return {**benv, "CHROME_EXTERNAL_DIR": str(tmp_path / "usr-share-chrome-ext")}


def install(env, built, *extra):
    return run([INSTALL, "--build", str(built), *extra], env)


def test_installs_binary_and_host_manifests_for_our_ids_only(ienv, built):
    r = install(ienv, built)
    assert r.returncode == 0, r.stderr
    home = Path(ienv["HOME"])
    binary = home / ".local/lib/passvault/browserpass-native"
    assert os.access(binary, os.X_OK)
    chrome = json.loads((home / ".config/google-chrome/NativeMessagingHosts/com.github.browserpass.native.json").read_text())
    assert chrome["path"] == str(binary) and chrome["type"] == "stdio"
    assert chrome["allowed_origins"] == [f"chrome-extension://{CID}/"]
    ff = json.loads((home / ".mozilla/native-messaging-hosts/com.github.browserpass.native.json").read_text())
    assert ff["path"] == str(binary) and ff["allowed_extensions"] == [FID]
    assert (home / ".local/share/passvault/browserpass.crx").read_text() == "crx"


def test_chromium_deb_profile_gets_a_manifest_when_present(ienv, built):
    (Path(ienv["HOME"]) / ".config/chromium").mkdir(parents=True)
    assert install(ienv, built).returncode == 0
    assert (Path(ienv["HOME"]) / ".config/chromium/NativeMessagingHosts/com.github.browserpass.native.json").is_file()


def test_no_sudo_without_chrome_system(ienv, built):
    r = install(ienv, built)
    assert "sudo" not in log(ienv)
    assert "--chrome-system" in r.stdout  # tells how to finish the Chrome install


def test_chrome_system_writes_external_extension_file(ienv, built, tmp_path):
    r = install({**ienv, "SUDO": ""}, built, "--chrome-system")
    assert r.returncode == 0, r.stderr
    ext = json.loads((tmp_path / "usr-share-chrome-ext" / f"{CID}.json").read_text())
    assert ext == {"external_crx": str(Path(ienv["HOME"]) / ".local/share/passvault/browserpass.crx"),
                   "external_version": "3.13.0"}


def test_chrome_system_uses_sudo_by_default(ienv, built):
    r = install(ienv, built, "--chrome-system")
    assert r.returncode != 0
    assert "sudo install" in log(ienv)


def test_open_firefox_needs_signed_xpi(ienv, built):
    r = install(ienv, built, "--open-firefox")
    assert r.returncode != 0 and "--sign-firefox" in r.stderr
    (built / "browserpass-firefox.xpi").write_text("signed")
    r = install(ienv, built, "--open-firefox")
    assert r.returncode == 0, r.stderr
    xpi = Path(ienv["HOME"]) / ".local/share/passvault/browserpass-firefox.xpi"
    assert f"firefox {xpi}" in log(ienv)


def test_missing_build_is_explained(ienv, tmp_path):
    r = run([INSTALL, "--build", str(tmp_path / "nothing")], ienv)
    assert r.returncode != 0 and "build-browserpass.sh" in r.stderr
