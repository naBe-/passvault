import { test } from "node:test";
import assert from "node:assert/strict";
import { ApiError, connect, createApi, entryUrl, fileUrl } from "../passvault/static/js/api.js";

function fakeFetch(responses) {
  const calls = [];
  const fn = async (url, init = {}) => {
    calls.push({ url, init });
    const r = responses.shift();
    if (r instanceof Error) throw r;
    const { status = 200, json = null } = r ?? {};
    return {
      ok: status >= 200 && status < 300,
      status,
      json: async () => { if (json === null) throw new SyntaxError("no body"); return json; },
    };
  };
  fn.calls = calls;
  return fn;
}

test("entryUrl encodes odd names as one segment", () => {
  for (const name of ["web/a b#?%+/ПИН", "-c"]) {
    assert.equal(entryUrl(name), "/api/v1/entries/" + encodeURIComponent(name));
  }
  assert.equal(entryUrl("a/x", "otp"), "/api/v1/entries/a%2Fx/otp");
  assert.equal(fileUrl("certs/c.p12"), "/api/v1/files/certs%2Fc.p12");
});

test("saveStructured sends PUT with JSON and CSRF", async () => {
  const f = fakeFetch([{ json: { path: "a" } }]);
  const api = createApi({ fetch: f, csrf: "C" });
  const body = { type: "login", secret: "pw", fields: {}, body: "", otp_uri: null };
  assert.deepEqual(await api.saveStructured("a", body), { path: "a" });
  const { url, init } = f.calls[0];
  assert.equal(url, "/api/v1/entries/a");
  assert.equal(init.method, "PUT");
  assert.equal(init.headers["X-CSRF-Token"], "C");
  assert.equal(init.headers["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(init.body), body);
});

test("GET requests carry no CSRF header requirement but work", async () => {
  const f = fakeFetch([{ json: { items: [{ path: "a", kind: "entry" }] } }]);
  const api = createApi({ fetch: f, csrf: "C" });
  assert.deepEqual(await api.items(), [{ path: "a", kind: "entry" }]);
  assert.equal(f.calls[0].init.method ?? "GET", "GET");
});

test("404 becomes ApiError not_found", async () => {
  const api = createApi({ fetch: fakeFetch([{ status: 404, json: { error: "not_found" } }]), csrf: "C" });
  await assert.rejects(api.getEntry("x"), (e) => e instanceof ApiError && e.code === "not_found" && e.status === 404);
});

test("401 becomes unauthorized", async () => {
  const api = createApi({ fetch: fakeFetch([{ status: 401, json: { error: "unauthorized" } }]), csrf: "C" });
  await assert.rejects(api.items(), (e) => e.code === "unauthorized");
});

test("non-JSON error body falls back to http_<status>", async () => {
  const api = createApi({ fetch: fakeFetch([{ status: 500 }]), csrf: "C" });
  await assert.rejects(api.items(), (e) => e.code === "http_500" && e.status === 500);
});

test("network failure becomes offline", async () => {
  const api = createApi({ fetch: fakeFetch([new TypeError("Failed to fetch")]), csrf: "C" });
  await assert.rejects(api.items(), (e) => e.code === "offline" && e.status === 0);
});

test("gpg error detail is kept", async () => {
  const api = createApi({ fetch: fakeFetch([{ status: 502, json: { error: "gpg_failed", detail: "No secret key" } }]), csrf: "C" });
  await assert.rejects(api.getEntry("x"), (e) => e.code === "gpg_failed" && e.detail === "No secret key");
});

test("remove returns undefined on 204", async () => {
  const f = fakeFetch([{ status: 204 }]);
  const api = createApi({ fetch: f, csrf: "C" });
  assert.equal(await api.remove("a"), undefined);
  assert.equal(f.calls[0].init.method, "DELETE");
});

test("uploadFile passes the blob through", async () => {
  const f = fakeFetch([{ json: { path: "c.p12" } }]);
  const blob = new Blob([new Uint8Array([0, 1, 2])]);
  await createApi({ fetch: f, csrf: "C" }).uploadFile("c.p12", blob);
  assert.equal(f.calls[0].init.body, blob);
  assert.equal(f.calls[0].init.method, "PUT");
  assert.equal(f.calls[0].init.headers["X-CSRF-Token"], "C");
});

test("other endpoints", async () => {
  const f = fakeFetch([
    { json: { path: "b" } }, { json: { code: "123456", remaining: 9 } },
    { json: { password: "x".repeat(8) } }, { json: { ok: false, detail: "no remote configured" } },
    { json: { commits: [{ hash: "h", date: "d", message: "m" }] } }, { json: { path: "a" } },
  ]);
  const api = createApi({ fetch: f, csrf: "C" });
  assert.deepEqual(await api.move("a", "b"), { path: "b" });
  assert.deepEqual(JSON.parse(f.calls[0].init.body), { to: "b" });
  assert.equal(f.calls[0].url, "/api/v1/entries/a/move");
  assert.equal((await api.otp("a")).code, "123456");
  assert.equal((await api.generate({ length: 8, symbols: false })).password.length, 8);
  assert.equal((await api.sync()).ok, false);
  assert.equal((await api.log(5)).length, 1);
  assert.equal(f.calls[4].url, "/api/v1/log?limit=5");
  await api.saveContent("a", "x\r\n");
  assert.deepEqual(JSON.parse(f.calls[5].init.body), { content: "x\r\n" });
});

test("connect fetches the session csrf", async () => {
  const f = fakeFetch([{ json: { csrf: "S" } }, { json: { path: "a" } }]);
  const api = await connect(f);
  await api.saveContent("a", "1");
  assert.equal(f.calls[0].url, "/api/v1/session");
  assert.equal(f.calls[1].init.headers["X-CSRF-Token"], "S");
});

test("import calls post JSON to the import endpoints", async () => {
  const f = fakeFetch([{ json: { session: "S" } }, { json: { session: "S" } }, { json: { results: [] } },
                       { json: { shredded: [], failed: [] } }]);
  const api = createApi({ fetch: f, csrf: "C" });
  await api.importScan("~/creds");
  await api.importChrome("~/p.csv");
  await api.importCommit("S", [{ id: "f0" }]);
  await api.importShred("S", ["f0"]);
  assert.deepEqual(f.calls.map((c) => [c.url, c.init.method, JSON.parse(c.init.body)]), [
    ["/api/v1/import/scan", "POST", { dir: "~/creds" }],
    ["/api/v1/import/chrome", "POST", { csv: "~/p.csv" }],
    ["/api/v1/import/commit", "POST", { session: "S", items: [{ id: "f0" }] }],
    ["/api/v1/import/shred", "POST", { session: "S", ids: ["f0"] }],
  ]);
});

test("ApiError keeps the response body (import problems)", async () => {
  const problems = [{ id: "f0", path: "x", problem: "exists" }];
  const api = createApi({ fetch: fakeFetch([{ status: 400, json: { error: "invalid_items", problems } }]), csrf: "C" });
  await assert.rejects(api.importCommit("S", []), (e) => e.code === "invalid_items" && e.data.problems[0].problem === "exists");
});
