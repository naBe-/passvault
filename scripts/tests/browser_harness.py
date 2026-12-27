"""Fake make / chrome / npx and a throwaway HOME for the browserpass build and install scripts."""
import os
from pathlib import Path

import pytest

from desktop_harness import REPO_ROOT, SCRIPTS, run  # noqa: F401

FAKE_MAKE = r"""#!/usr/bin/env bash
echo "make $*" >> "$FAKE_LOG"
dir=.
args=()
while [[ $# -gt 0 ]]; do
  case "$1" in -C) dir="$2"; shift 2 ;; *) args+=("$1"); shift ;; esac
done
for t in "${args[@]}"; do
  case "$t" in
    browserpass) printf '#!/bin/sh\necho native\n' > "$dir/browserpass"; chmod +x "$dir/browserpass" ;;
    chromium|firefox)
      command -v yarn >/dev/null || { echo "no yarn on PATH" >&2; exit 3; }
      mkdir -p "$dir/$t"; cp "$dir/src/manifest-$t.json" "$dir/$t/manifest.json"; echo js > "$dir/$t/app.js" ;;
  esac
done
"""

FAKE_CHROME = r"""#!/usr/bin/env bash
echo "chrome $*" >> "$FAKE_LOG"
for a in "$@"; do
  case "$a" in --pack-extension=*) d="${a#--pack-extension=}" ;; --pack-extension-key=*) k="${a#--pack-extension-key=}" ;; esac
done
[[ -f "$k" ]] || exit 4
echo crx > "$d.crx"
"""

FAKE_NPX = r"""#!/usr/bin/env bash
echo "npx $*" >> "$FAKE_LOG"
while [[ $# -gt 0 ]]; do
  case "$1" in --artifacts-dir) mkdir -p "$2"; echo signed > "$2/browserpass-signed.xpi"; shift 2 ;; *) shift ;; esac
done
"""


@pytest.fixture
def benv(tmp_path):
    home, bin_ = tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    bin_.mkdir()
    for name, body in (("make", FAKE_MAKE), ("chrome", FAKE_CHROME), ("npx", FAKE_NPX)):
        (bin_ / name).write_text(body)
        (bin_ / name).chmod(0o755)
    return {"PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
            "CHROME": str(bin_ / "chrome"), "FAKE_LOG": str(tmp_path / "log"),
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


def log(env) -> str:
    p = Path(env["FAKE_LOG"])
    return p.read_text() if p.exists() else ""
