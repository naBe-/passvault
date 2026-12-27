import { test } from "node:test";
import assert from "node:assert/strict";
import { copyWithClear } from "../passvault/static/js/clipboard.js";

function env({ failWrite = () => false } = {}) {
  const timers = [];
  const clip = { value: null, writes: 0,
    async writeText(t) { clip.writes++; if (failWrite(t, clip.writes)) throw new Error("denied"); clip.value = t; } };
  return {
    clip, timers,
    deps: {
      clipboard: clip,
      setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
      clearTimeout: (id) => { if (timers[id - 1]) timers[id - 1].fn = () => {}; },
    },
    fire: async (i) => { await timers[i].fn(); },
  };
}

test("copies then clears after the given seconds", async () => {
  const e = env();
  await copyWithClear("pw", 45, e.deps);
  assert.equal(e.clip.value, "pw");
  assert.equal(e.timers[0].ms, 45000);
  await e.fire(0);
  assert.equal(e.clip.value, "");
});

test("a newer copy is not cleared by the older timer", async () => {
  const e = env();
  await copyWithClear("one", 45, e.deps);
  await copyWithClear("two", 45, e.deps);
  await e.fire(0);
  assert.equal(e.clip.value, "two");
  await e.fire(1);
  assert.equal(e.clip.value, "");
});

test("cancel prevents clearing", async () => {
  const e = env();
  const cancel = await copyWithClear("pw", 45, e.deps);
  cancel();
  await e.fire(0);
  assert.equal(e.clip.value, "pw");
});

test("failing clear is swallowed", async () => {
  const e = env({ failWrite: (t) => t === "" });
  await copyWithClear("pw", 45, e.deps);
  await assert.doesNotReject(e.fire(0));
});

test("failing first write rejects", async () => {
  const e = env({ failWrite: () => true });
  await assert.rejects(copyWithClear("pw", 45, e.deps));
  assert.equal(e.timers.length, 0);
});
