# Passvault GNOME app

A native GTK4/libadwaita client of the local passvault backend (`gui/`). It has no crypto or
`pass` logic of its own: everything goes through the backend's `/api/v1` on `127.0.0.1`,
authenticated with the token from `$XDG_RUNTIME_DIR/passvault/session.json`.

## Run

```bash
gnome/passvault-gnome                # starts the backend in the background if needed
scripts/install-desktop.sh           # adds "Passvault" (this app) and "Passvault Web" to the app grid
```

It runs on the system Python (`/usr/bin/python3`), which provides PyGObject, GTK 4 and
libadwaita (Ubuntu: `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`). The backend must be
installed first in `gui/.venv` (`python3 -m venv gui/.venv && gui/.venv/bin/pip install
--require-hashes -r gui/requirements.lock && gui/.venv/bin/pip install --no-deps -e gui`). To use another backend command, set
`PASSVAULT_GUI_CMD`.

- Passphrases are asked by gpg-agent's pinentry dialog, never by the app.
- Copied secrets are cleared from the clipboard after 45 s if the clipboard still holds them,
  and when the app quits.
- While the app is open it pings the backend every 2 minutes, so the backend's 15-minute
  idle exit never fires under it. After you quit, the backend exits on its own when idle.

## Test

```bash
cd gnome
/usr/bin/python3 -m venv --system-site-packages .venv
.venv/bin/pip install --require-hashes -r requirements-dev.lock
.venv/bin/pytest -q
```

The tests start real backends (`gui/.venv/bin/passvault-gui`) on throwaway stores with a
throwaway GPG key, and drive the GTK UI on a private headless `gtk4-broadwayd` display, with
no session bus. They never touch `~/.password-store`, `~/.gnupg` or your desktop session.
UI tests fail (not skip) if broadway is installed but GTK cannot open it. They are skipped
only when `gtk4-broadwayd` is not installed.
