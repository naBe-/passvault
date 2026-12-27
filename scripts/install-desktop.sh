#!/usr/bin/env bash
# Install the Passvault launchers into the GNOME app grid (per user):
#   Passvault      - the native GNOME app (gnome/passvault-gnome)
#   Passvault Web  - the browser UI (gui/.venv/bin/passvault-gui)
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Exec= paths are double-quoted (Desktop Entry spec); these characters would
# need nested escaping there, so refuse them instead of writing a broken file.
case "$repo" in
  *[\"\`\$\\%]*) echo "install-desktop.sh: the repo path cannot be used in a launcher" \
                      "(contains one of \" \` \$ \\ %): $repo" >&2; exit 1 ;;
esac

dest="${HOME}/.local/share/applications"
mkdir -p "$dest"

sed_escape() { local s="${1//\\/\\\\}"; s="${s//&/\\&}"; printf '%s' "${s//|/\\|}"; }
icon="$(sed_escape "${repo}/gui/passvault/static/icon.svg")"

install_one() {  # template, exec path, output file name
  sed -e "s|@EXEC@|\"$(sed_escape "$2")\"|" -e "s|@ICON@|${icon}|" "$1" > "${dest}/$3"
  echo "installed ${dest}/$3"
}

install_one "${repo}/gui/passvault.desktop.in" "${repo}/gui/.venv/bin/passvault-gui" passvault.desktop
install_one "${repo}/gnome/local.passvault.Passvault.desktop.in" "${repo}/gnome/passvault-gnome" \
  local.passvault.Passvault.desktop
