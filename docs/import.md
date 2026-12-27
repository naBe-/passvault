# Importing existing credentials

The web app (`passvault-gui`) has an **Import…** button in the top bar. It imports from two kinds of source:

- **Chrome password export (CSV).** Also works with Firefox's export.
- **A folder of loose credential files**, like `~/projects/devopsbot`.

Nothing is written until you have reviewed the list and pressed **Import**. Originals are never deleted on their own.

## Chrome

1. In Chrome, open Settings › Passwords › Export passwords and save the CSV, for example to `~/Downloads/Chrome Passwords.csv`.
2. In passvault, open **Import…**, choose **Chrome password export (CSV)**, enter the file's path and press **Scan**.
3. Each row becomes a login entry at `web/<site>/<username>`:
   - the password on the first line;
   - then `login:` and `url:` lines;
   - then Chrome's note, if any.

   Android app logins go to `android/<package>/<username>`, and rows without a username go to `…/no-username`.
4. Rows are proposed as follows:
   - Chrome lists a login once per URL it was saved on. When the site, user and password are all the same, the extra rows are marked **duplicate** and not selected.
   - When the site and user match but the password differs, the second row gets a `-2` suffix.
   - A row whose path already exists in the vault is not selected. To import it, tick **Overwrite existing** or change the path.
5. Press **Import**. Every entry is written, decrypted again and compared with what was meant to be stored, and the results are listed.
6. If every entry was verified, you are offered to **shred** the CSV (`shred -u`). It's optional, and you confirm it first. If you did not import every row, the confirmation tells you how many rows would be lost.

## A folder of loose files

1. Open **Import…**, choose **Folder of credential files**, enter the folder and press **Scan**.
2. Each file is classified:

   | kind | what it looks like | stored as |
   |---|---|---|
   | token | one line, and the name mentions token / key / secret / api | `token` entry |
   | password | one line, and the name mentions pwd / pass | `login` entry, password only |
   | labelled | `user: …` / `password: …` fields, possibly with some prose (kept as notes), or a `Label: user / password` line, or a two-line user + password file whose name says user / account / creds | `login` or `token` with fields |
   | multi | several accounts in one file | split into one login per account (untick **Split** to keep it as one note) |
   | env | `KEY=VALUE` lines (optionally `export KEY=VALUE`) | verbatim `env` |
   | pem | `-----BEGIN …` keys and certificates | verbatim `key` |
   | kubeconfig | `kind: Config` | verbatim `config` |
   | unknown | anything else | proposed as a `note`, **not selected** |
   | project | code, docs, build files (`*.py`, `Makefile`, `README`, `*.tf`, …) | collapsed list, **not selected** |

   Some things are not read at all. They are listed under "Not read": hidden folders such as `.git`, `node_modules`, virtualenvs, build output, binaries, symlinks, and files over 256 KiB.
3. Proposed paths start with the folder's name:
   - A top-level file is grouped by the first word of its name: `hetzner_cluster_api_token` → `devopsbot/hetzner/cluster-api-token`.
   - A file in a subfolder keeps its folder: `nebius/private.pem` → `devopsbot/nebius/private.pem`.
   - Every path can be edited before importing.
4. Review the list:
   - tick or untick each file;
   - change its type or path;
   - split multi-account files;
   - tick **Overwrite existing** where a path already exists.

   Values are masked. Press **Show** to see one. The **Import** button stays disabled while any selected row has a problem: an invalid path, a path used twice, or an existing path without Overwrite.
5. Press **Import**. Each entry is read back from the vault and compared.
6. Only originals whose entries were all verified are offered for shredding, and none is selected by default. A file that changed on disk since the scan is refused.

## API

The import runs through the same local API as the rest of the GUI:

- `POST /api/v1/import/scan {"dir": "~/projects/devopsbot"}` and `POST /api/v1/import/chrome {"csv": "~/Downloads/Chrome Passwords.csv"}` return:
  ```
  {session, source, candidates: [{id, source, kind, type, path, action, reason,
   exists, type_locked, preview, accounts: [{path, preview}]}], skipped: [{source, reason}]}
  ```
  The proposals are held in the server's memory. Only one import session exists at a time: a new scan replaces the previous one.
- `POST /api/v1/import/commit {session, items: [{id, path, type, overwrite, split, account_paths}]}` does one of two things:
  - If any item has a problem, it returns `400 {"error": "invalid_items", "problems": [...]}` and writes nothing.
  - Otherwise it returns `{results: [{id, path, ok, error}]}`.
- `POST /api/v1/import/shred {session, ids}` takes candidate ids, or `"csv"` for a Chrome session, and returns `{shredded, failed}`.
- A request with an old session id gets `409 {"error": "stale_session"}`.

Clients name files by candidate id only, so the server never reads or shreds a path that a client sent at commit or shred time.
