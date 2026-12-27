import { test } from "node:test";
import assert from "node:assert/strict";
import { buildTree, filterItems, fuzzyScore } from "../passvault/static/js/tree.js";

const it = (path, kind = "entry") => ({ path, kind });

test("fuzzyScore matches subsequences case-insensitively", () => {
  assert.notEqual(fuzzyScore("ghp", "web/github.com/pavel"), null);
  assert.notEqual(fuzzyScore("GIT", "web/github.com"), null);
  assert.equal(fuzzyScore("zz", "web/github.com"), null);
});

test("all tokens must match; tighter matches score better", () => {
  const a = fuzzyScore("git pav", "web/github.com/pavel");
  const b = fuzzyScore("git pav", "git/hub/xpaxvx");
  assert.ok(a !== null && b !== null && a < b);
  assert.equal(fuzzyScore("git nope", "web/github.com/pavel"), null);
});

test("filterItems: empty query returns all sorted", () => {
  const items = [it("b"), it("a/c"), it("a/b")];
  assert.deepEqual(filterItems(items, "  ").map((i) => i.path), ["a/b", "a/c", "b"]);
});

test("filterItems ranks by score then path", () => {
  const items = [it("x/github"), it("web/github.com/pavel"), it("other")];
  assert.deepEqual(filterItems(items, "github").map((i) => i.path), ["x/github", "web/github.com/pavel"]);
});

test("filterItems is fast on 2000 items", () => {
  const items = Array.from({ length: 2000 }, (_, i) =>
    it(`dev${i % 50}/service-${i}/token-${(i * 7919) % 1000}`));
  const t0 = performance.now();
  filterItems(items, "dev tok");
  assert.ok(performance.now() - t0 < 50, "too slow");
});

test("buildTree nests by path segments", () => {
  const root = buildTree([it("a/b"), it("a/c"), it("d")]);
  assert.deepEqual([...root.children.keys()], ["a", "d"]);
  const a = root.children.get("a");
  assert.equal(a.children.size, 2);
  assert.equal(a.item, null);
  assert.equal(a.path, "a");
  assert.deepEqual(root.children.get("d").item, it("d"));
  assert.equal(a.children.get("b").path, "a/b");
});

test("buildTree: folder that is also an entry", () => {
  const root = buildTree([it("a"), it("a/b")]);
  const a = root.children.get("a");
  assert.deepEqual(a.item, it("a"));
  assert.equal(a.children.size, 1);
});
