import os
import stat
import subprocess
from pathlib import Path

import pytest

from desktop_harness import REPO_ROOT, SCRIPTS, run

BUILD = str(SCRIPTS / "build-android.sh")
INSTALL = str(SCRIPTS / "install-android.sh")

FAKE_GRADLEW = r"""#!/usr/bin/env bash
{ echo "gradlew $*"; echo "JAVA_HOME=$JAVA_HOME"; echo "ANDROID_HOME=$ANDROID_HOME"; cat keystore.properties
  awk -F= '/^[a-z]/{v[$1]=substr($0, index($0, "=") + 1)} END{for (k in v) print "PROP " k "=" v[k]}' gradle.properties
  echo "HTTPS_PORT_BLOCK=$(grep -c https_scheme_with_port_title app/src/main/java/app/passwordstore/ui/git/config/GitServerConfigActivity.kt)"
} >> "$FAKE_LOG"
[[ "${FAKE_GRADLE_FAIL:-0}" == 0 ]] || exit 1
mkdir -p app/build/outputs/apk/free/release
echo apk > app/build/outputs/apk/free/release/aps-free_1.14.0-SNAPSHOT.apk
"""

FAKE_ADB = r"""#!/usr/bin/env bash
echo "adb $*" >> "$FAKE_LOG"
case "$1" in
  devices) printf 'List of devices attached\n%b' "${FAKE_DEVICES:-}" ;;
  install) echo "${FAKE_INSTALL_OUT:-Success}"; [[ "${FAKE_INSTALL_OUT:-Success}" == Success ]] ;;
esac
"""


@pytest.fixture
def aenv(tmp_path):
    home, bin_ = tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    bin_.mkdir()
    for name, body in (("gradlew", FAKE_GRADLEW), ("adb", FAKE_ADB)):
        (bin_ / name).write_text(body)
        (bin_ / name).chmod(0o755)
    sdk = tmp_path / "sdk"
    sdk.mkdir()
    return {"PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
            "GRADLEW": str(bin_ / "gradlew"), "PASSVAULT_JVM_DIRS": "/usr/lib/jvm " + str(Path.home() / ".gradle/jdks"), "ANDROID_HOME": str(sdk), "FAKE_LOG": str(tmp_path / "log"),
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


def log(env):
    p = Path(env["FAKE_LOG"])
    return p.read_text() if p.exists() else ""


# -- build -------------------------------------------------------------------------
def test_build_creates_private_keystore_and_copies_apk(aenv, tmp_path):
    out = tmp_path / "out"
    r = run([BUILD, "--out", str(out)], aenv)
    assert r.returncode == 0, r.stderr
    assert (out / "passvault-aps-free.apk").read_text() == "apk\n"
    cfg = Path(aenv["HOME"]) / ".config/passvault/android"
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o700
    for f in ("release.jks", "keystore.properties"):
        assert stat.S_IMODE((cfg / f).stat().st_mode) == 0o600
    props = dict(l.split("=", 1) for l in (cfg / "keystore.properties").read_text().split())
    assert props["storeFile"] == str(cfg / "release.jks") and props["keyAlias"] == "passvault"
    assert len(props["storePassword"]) >= 24
    listed = subprocess.run(["keytool", "-list", "-keystore", str(cfg / "release.jks"),
                             "-storepass", props["storePassword"]], capture_output=True, text=True)
    assert listed.returncode == 0 and "passvault" in listed.stdout
    assert "gradlew --no-daemon :app:assembleFreeRelease" in log(aenv)
    assert f"ANDROID_HOME={aenv['ANDROID_HOME']}" in log(aenv)


def test_build_reuses_keystore(aenv, tmp_path):
    out = tmp_path / "out"
    assert run([BUILD, "--out", str(out)], aenv).returncode == 0
    ks = (Path(aenv["HOME"]) / ".config/passvault/android/release.jks").read_bytes()
    assert run([BUILD, "--out", str(out)], aenv).returncode == 0
    assert (Path(aenv["HOME"]) / ".config/passvault/android/release.jks").read_bytes() == ks


def fake_jdk(root, name, javac=True):
    d = root / name / "bin"
    d.mkdir(parents=True)
    for tool in ("java", "keytool") + (("javac",) if javac else ()):
        (d / tool).symlink_to(subprocess.run(["which", tool if tool != "javac" else "java"],
                                             capture_output=True, text=True).stdout.strip())
    return root / name


def test_build_picks_a_full_jdk_gradle_can_run_on(aenv, tmp_path):
    jvm = tmp_path / "jvm"
    fake_jdk(jvm, "java-21-openjdk-amd64", javac=False)          # a JRE: no compiler
    jdk = fake_jdk(jvm, "java-17-openjdk-amd64")
    fake_jdk(jvm, "java-25-openjdk-amd64")                       # Gradle 8.10 cannot run on 25
    env = {**aenv, "PASSVAULT_JVM_DIRS": str(jvm)}
    assert run([BUILD, "--out", str(tmp_path / "out")], env).returncode == 0
    assert f"JAVA_HOME={jdk}" in log(env)


def test_build_explains_missing_jdk(aenv, tmp_path):
    jvm = tmp_path / "jvm"
    fake_jdk(jvm, "java-21-openjdk-amd64", javac=False)
    r = run([BUILD, "--out", str(tmp_path / "out")], {**aenv, "PASSVAULT_JVM_DIRS": str(jvm)})
    assert r.returncode != 0 and "openjdk-21-jdk-headless" in r.stderr


def test_build_leaves_fork_clean_and_reports_gradle_failure(aenv, tmp_path):
    r = run([BUILD, "--out", str(tmp_path / "out")], {**aenv, "FAKE_GRADLE_FAIL": "1"})
    assert r.returncode != 0
    st = subprocess.run(["git", "-C", str(REPO_ROOT / "forks/Android-Password-Store"), "status", "--porcelain"],
                        capture_output=True, text=True).stdout
    assert st == ""


def test_build_needs_the_sdk(aenv, tmp_path):
    r = run([BUILD, "--out", str(tmp_path / "out")], {**aenv, "ANDROID_HOME": str(tmp_path / "none")})
    assert r.returncode != 0 and "Android SDK" in r.stderr


# -- install -----------------------------------------------------------------------
@pytest.fixture
def apk(tmp_path):
    p = tmp_path / "x.apk"
    p.write_text("apk")
    return p


def test_install_one_device(aenv, apk):
    r = run([INSTALL, "--apk", str(apk)], {**aenv, "FAKE_DEVICES": "R5CX123\tdevice\n"})
    assert r.returncode == 0, r.stderr
    assert f"adb install -r {apk}" in log(aenv)


@pytest.mark.parametrize("devices, msg", [
    ("", "no phone"),
    ("A\tdevice\nB\tdevice\n", "ANDROID_SERIAL"),
    ("A\tunauthorized\n", "allow USB debugging"),
])
def test_install_device_problems(aenv, apk, devices, msg):
    r = run([INSTALL, "--apk", str(apk)], {**aenv, "FAKE_DEVICES": devices})
    assert r.returncode != 0 and msg in r.stderr
    assert "adb install" not in log(aenv)


def test_install_with_serial_skips_device_count(aenv, apk):
    r = run([INSTALL, "--apk", str(apk)], {**aenv, "FAKE_DEVICES": "A\tdevice\nB\tdevice\n", "ANDROID_SERIAL": "B"})
    assert r.returncode == 0, r.stderr


def test_install_signature_conflict_is_explained_not_forced(aenv, apk):
    r = run([INSTALL, "--apk", str(apk)], {**aenv, "FAKE_DEVICES": "A\tdevice\n",
                                          "FAKE_INSTALL_OUT": "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: x]"})
    assert r.returncode != 0 and "signed with a different key" in r.stderr
    assert "uninstall" not in log(aenv)


def props(env):
    return dict(l[5:].split("=", 1) for l in log(env).splitlines() if l.startswith("PROP "))


def test_default_build_keeps_upstream_gradle_settings(aenv, tmp_path):
    assert run([BUILD, "--out", str(tmp_path / "out")], aenv).returncode == 0
    p = props(aenv)
    assert p["org.gradle.parallel"] == "true" and "kotlin.compiler.execution.strategy" not in p


def test_low_memory_build_limits_gradle_and_kotlin(aenv, tmp_path):
    r = run([BUILD, "--out", str(tmp_path / "out"), "--low-memory"], aenv)
    assert r.returncode == 0, r.stderr
    p = props(aenv)
    assert p["org.gradle.parallel"] == "false"
    assert p["org.gradle.workers.max"] == "1"
    assert p["kotlin.compiler.execution.strategy"] == "in-process"
    assert "-Xmx2560m" in p["org.gradle.jvmargs"] and "kotlin.daemon" not in p["org.gradle.jvmargs"]
    st = subprocess.run(["git", "-C", str(REPO_ROOT / "forks/Android-Password-Store"), "status", "--porcelain"],
                        capture_output=True, text=True).stdout
    assert st == ""


ACTIVITY = "app/src/main/java/app/passwordstore/ui/git/config/GitServerConfigActivity.kt"


def test_build_applies_passvault_patches_to_the_copy(aenv, tmp_path):
    fork = REPO_ROOT / "forks/Android-Password-Store"
    assert "https_scheme_with_port_title" in (fork / ACTIVITY).read_text()
    r = run([BUILD, "--out", str(tmp_path / "out")], aenv)
    assert r.returncode == 0, r.stderr
    assert "HTTPS_PORT_BLOCK=0" in log(aenv)  # the HTTPS custom-port refusal is gone
    assert "0001-accept-https-url-with-port.patch" in r.stdout
    st = subprocess.run(["git", "-C", str(fork), "status", "--porcelain"], capture_output=True, text=True).stdout
    assert st == ""


def test_build_stops_when_a_patch_no_longer_applies(aenv, tmp_path):
    patches = tmp_path / "patches"
    patches.mkdir()
    (patches / "0001-stale.patch").write_text(
        "--- a/README.md\n+++ b/README.md\n@@ -1,1 +1,1 @@\n-no such line here\n+x\n")
    r = run([BUILD, "--out", str(tmp_path / "out")], {**aenv, "PASSVAULT_APS_PATCHES": str(patches)})
    assert r.returncode != 0
    assert "0001-stale.patch" in r.stderr and "no longer applies" in r.stderr
    assert "gradlew" not in log(aenv)
