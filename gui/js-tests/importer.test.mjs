import { test } from "node:test";
import assert from "node:assert/strict";
import { commitItems, initialRows, rowProblems, sections, shreddable } from "../passvault/static/js/importer.js";

const CANDS = [
  { id: "f0", source: "a_token", kind: "token", type: "token", path: "x/a/token", action: "import",
    reason: "", exists: false, type_locked: false, preview: "t", accounts: [] },
  { id: "f1", source: "mail", kind: "multi", type: "note", path: "x/mail", action: "import", reason: "",
    exists: false, type_locked: false, preview: "p",
    accounts: [{ path: "x/mail/a", preview: "1" }, { path: "x/mail/b", preview: "2" }] },
  { id: "f2", source: "old_pwd", kind: "password", type: "login", path: "x/old/pwd", action: "skip",
    reason: "exists in vault", exists: true, type_locked: false, preview: "p", accounts: [] },
  { id: "f3", source: "notes", kind: "unknown", type: "note", path: "x/notes", action: "skip",
    reason: "not recognised", exists: false, type_locked: false, preview: "n", accounts: [] },
  { id: "f4", source: "app.py", kind: "project", type: "note", path: "x/app.py", action: "skip",
    reason: "project file", exists: false, type_locked: false, preview: "", accounts: [] },
];

test("initial rows follow the server's proposal; multi-account files split by default", () => {
  const rows = initialRows(CANDS);
  assert.deepEqual(rows.map((r) => r.selected), [true, true, false, false, false]);
  assert.equal(rows[1].split, true);
  assert.deepEqual(rows[1].accountPaths, ["x/mail/a", "x/mail/b"]);
  assert.equal(rows[0].split, false);
  assert.equal(rows[2].overwrite, false);
});

test("commit items carry only selected rows, split rows send account paths", () => {
  const rows = initialRows(CANDS);
  rows[0].path = "  /x/renamed/ ";
  assert.deepEqual(commitItems(rows), [
    { id: "f0", path: "x/renamed", type: "token", overwrite: false, split: false, account_paths: [] },
    { id: "f1", path: "x/mail", type: "note", overwrite: false, split: true, account_paths: ["x/mail/a", "x/mail/b"] },
  ]);
});

test("problems: invalid path, duplicate across rows and accounts, existing without overwrite", () => {
  const rows = initialRows(CANDS);
  rows[0].path = "x/mail/a";                 // clashes with an account path of row f1
  rows[2].selected = true;                   // exists, no overwrite
  rows[3].selected = true;
  rows[3].path = "bad//path";
  const p = rowProblems(rows, new Set(["x/old/pwd"]));
  assert.match(p.get("f0"), /used twice/);
  assert.match(p.get("f1"), /used twice/);
  assert.match(p.get("f2"), /already in the vault/);
  assert.match(p.get("f3"), /empty folder name/);
  rows[2].overwrite = true;
  assert.equal(rowProblems(rows, new Set(["x/old/pwd"])).get("f2"), undefined);
});

test("unselected rows never report problems", () => {
  const rows = initialRows(CANDS);
  rows[4].path = "";
  assert.equal(rowProblems(rows, new Set()).size, 0);
});

test("sections: recognised first, then unrecognised, then project files", () => {
  const s = sections(initialRows(CANDS));
  assert.deepEqual(s.map((x) => [x.key, x.rows.map((r) => r.id)]),
    [["found", ["f0", "f1", "f2"]], ["unknown", ["f3"]], ["project", ["f4"]]]);
});

test("shreddable sources: folder ids whose writes all verified; chrome csv only when everything verified", () => {
  const results = [
    { id: "f0", path: "a", ok: true }, { id: "f1", path: "b", ok: true }, { id: "f1", path: "c", ok: false },
  ];
  assert.deepEqual(shreddable("folder", results), ["f0"]);
  assert.deepEqual(shreddable("chrome", results), []);
  assert.deepEqual(shreddable("chrome", results.slice(0, 2)), ["csv"]);
  assert.deepEqual(shreddable("chrome", []), []);
});

test("overwrite is offered when the path or any account path is already in the vault", async () => {
  const { offersOverwrite } = await import("../passvault/static/js/importer.js");
  const rows = initialRows(CANDS);
  assert.equal(offersOverwrite(rows[2], new Set()), true);              // server said exists
  assert.equal(offersOverwrite(rows[1], new Set(["x/mail/b"])), true);  // an account path exists
  assert.equal(offersOverwrite(rows[0], new Set(["x/mail/b"])), false);
});
