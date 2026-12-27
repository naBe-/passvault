# Devices: browser autofill and the phone app

The autofill apps are forks of upstream projects. They are built from the sources pinned in `forks/` and signed with your own keys:

| fork | pinned at | what it is |
|---|---|---|
| `forks/browserpass-extension` | 3.13.0 | the Chrome / Firefox extension |
| `forks/browserpass-native` | v3.1.2 | the native host the extension calls; it runs your local `gpg` |
| `forks/Android-Password-Store` | `latest` snapshot (2024-10-10) | the phone app: autofill, built-in OpenPGP, git sync |

Android-Password-Store was archived upstream on 2024-10-15, so the snapshot is its final code. The `v1.13.5` tag is a 2021 build that needs OpenKeychain.

The builds never edit `forks/`. They copy the sources into a temporary folder and change only the manifests:
- **Chrome:** our own key, so our extension has its own stable id.
- **Firefox:** our own add-on id, because upstream's id is taken on addons.mozilla.org.

## Your signing material (back it up)

All of this sits in `~/.config/passvault/` (mode 0700). None of it goes into the repo:

| file | made by | lose it and… |
|---|---|---|
| `browserpass/chrome-key.pem` | first `build-browserpass.sh` | the Chrome extension gets a new id. Re-run the install; Chrome sees it as a different extension. |
| `browserpass/firefox-id` | first `build-browserpass.sh` | Firefox sees a new add-on. Remove the old one. |
| `android/release.jks`, `android/keystore.properties` | first `build-android.sh` | phone updates fail. You'd have to uninstall the app, which wipes its keys and settings, and set it up again. |

One way to back it up is to put the keystore passwords into the vault and keep a copy of the folder offline.

## Desktop (Chrome and Firefox)

```bash
scripts/build-browserpass.sh            # native host + CRX + unsigned XPI, in build/browserpass/
scripts/install-browserpass.sh          # per user: host binary and manifests, no sudo
```

**Chrome** (Google Chrome deb):
- To have Chrome install the extension itself, run `scripts/install-browserpass.sh --chrome-system`. It writes one file, `/usr/share/google-chrome/extensions/<id>.json`, with sudo. Then restart Chrome.
- Fallback: in `chrome://extensions`, turn on Developer mode, choose "Load unpacked" and pick `build/browserpass/chromium`.

**Firefox** (release, including the Ubuntu snap): it runs signed add-ons only.
1. On addons.mozilla.org, sign in or create a free account. Open Developer Hub › Manage API Keys.
2. Run:
   ```bash
   AMO_JWT_ISSUER=user:… AMO_JWT_SECRET=… scripts/build-browserpass.sh --sign-firefox
   scripts/install-browserpass.sh --open-firefox      # click "Add"
   ```
   Signing is unlisted: the add-on is not published, and Mozilla only signs it. The signed XPI keeps working without Mozilla.

The snap Firefox reaches the native host through the desktop portal, which reads `~/.mozilla/native-messaging-hosts`, and that's where the install writes it.

The Chromium snap is not supported: its confinement does not run host programs from your home folder. Use Google Chrome.

Afterwards, open the extension's options and check that it lists `~/.password-store`. Then press Ctrl+Shift+L on a login page.

## Phone (Galaxy S24)

Install the app **before** runbook step 7 (`docs/sync-server.md`), because that step hands the phone key to it.

1. On the phone:
   - Settings › About phone › Software information › tap "Build number" 7 times.
   - Then Developer options › USB debugging: on.
   - Settings › Security and privacy › Auto Blocker: off while installing. It blocks app installs over USB; you can turn it back on afterwards.
   - Connect the phone by USB and allow this computer.
2. Build and install:
   ```bash
   scripts/build-android.sh       # first run: creates the signing key, downloads Gradle, a JDK 17 and SDK parts
                                  # short on memory? add --low-memory (slower, about 3 GiB)
   scripts/install-android.sh
   ```
   If the phone already has a Password Store app from the Play Store, it is signed with a different key. Remove it on the phone first; the script will not do that for you.
3. **Key:** run runbook step 7. When `phone-key.sh` asks, import the key on the phone:
   - In Password Store: Settings › Key manager (or "Import PGP key").
   - Pick the file from `Download/` and enter the phone key's passphrase.
   - Press Enter on the desktop; the script then deletes the file from the phone.
4. **Clone:** choose "Clone Remote Repo" (or Settings › Edit Git server settings):
   - Repository URL: `https://phone@vault.vgorata.com:8443/password-store.git`
     The upstream app refuses HTTPS URLs with a port; our build carries a patch that accepts them (see Updating). If the app offers to remove the port, it is not our build: rebuild and reinstall.
   - Authentication Mode: username/password. Enter the `phone` password from runbook step 5; the app can remember it.
   - Branch: `main` (or whatever branch your vault uses).
5. **Autofill:**
   - In the app: Settings › Autofill › Enable Autofill.
   - On the S24: Settings › General management › Passwords, passkeys and autofill › Preferred service › Password Store.
6. **Sync:** pull down on the list. Settings › "Rebase on pull" keeps the history linear like the desktop's Sync.

Menu names are from the app's final sources. Samsung's own settings menus can change slightly between One UI versions.

## Updating

- **App updates:** rebuild and re-run the install scripts. Updates install over the old version because the signing keys are the same.
- **Chrome after an extension version change:** run `install-browserpass.sh --chrome-system` again. The external-extension file names the version, and Chrome only picks up a new CRX when that version changes.
- **Moving a pin to a newer upstream release:**
  ```bash
  scripts/forks.sh status
  scripts/forks.sh pin browserpass-extension 3.14.0      # stages the new pin
  scripts/build-browserpass.sh && scripts/install-browserpass.sh   # try it
  git commit -m "forks: browserpass-extension 3.14.0"
  ```
  Our changes are applied at build time: manifest edits for the browser extension, and the patches in `patches/android-password-store/` for the phone app (today one: accept HTTPS URLs with a port). The forks stay untouched, so moving a pin never needs a merge. If a patch no longer applies to a new pin, `build-android.sh` stops and names it; update the patch, then build again. The extension and the native host must stay compatible: upstream releases them as matching 3.x pairs.
- **Keeping copies of the forks on your own git host:**
  ```bash
  scripts/forks.sh use-fork browserpass-extension ssh://git@<your-host>/<you>/browserpass-extension.git
  scripts/forks.sh publish browserpass-extension         # pushes the pinned commit to branch "passvault"
  git commit .gitmodules -m "forks: use own fork of browserpass-extension"
  ```
  Upstream stays as the `upstream` remote, so later pins still fetch from it.
