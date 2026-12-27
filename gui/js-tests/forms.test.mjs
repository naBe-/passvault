import { test } from "node:test";
import assert from "node:assert/strict";
import { TEMPLATES, TYPES, entryToForm, formToBody, suggestPath, validatePath } from "../passvault/static/js/forms.js";

test("types and templates", () => {
  assert.deepEqual(TYPES, ["login", "token", "note", "key", "env", "config", "file"]);
  assert.deepEqual(TEMPLATES.login.map((f) => f.name), ["secret", "login", "url", "otp_uri", "body"]);
  assert.deepEqual(TEMPLATES.token.map((f) => f.name), ["secret", "service", "scope", "expires", "body"]);
  assert.deepEqual(TEMPLATES.note.map((f) => f.name), ["body"]);
  for (const t of ["key", "env", "config"]) assert.deepEqual(TEMPLATES[t].map((f) => f.name), ["body"]);
});

test("login round-trip keeps extra fields, order, otp and body", () => {
  const E = { type: "login", secret: "pw", fields: { login: "me", type: "ssh", "Q.1": "a" },
              body: "n\n", otp_uri: "otpauth://totp/x?secret=AA", content: "…" };
  const form = entryToForm(E);
  assert.deepEqual(form.extraFields, [["type", "ssh"], ["Q.1", "a"]]);
  const out = formToBody(form);
  assert.equal(out.kind, "structured");
  assert.deepEqual(Object.entries(out.body.fields), Object.entries(E.fields));
  assert.equal(out.body.otp_uri, E.otp_uri);
  assert.equal(out.body.body, E.body);
  assert.equal(out.body.secret, "pw");
  assert.equal(out.body.type, "login");
});

test("template field order is preserved before extras", () => {
  const E = { type: "login", secret: "pw", fields: { url: "u", login: "me", x: "1" }, body: "", otp_uri: null };
  assert.deepEqual(Object.keys(formToBody(entryToForm(E)).body.fields), ["url", "login", "x"]);
});

test("empty template fields are not written", () => {
  const form = entryToForm({ type: "login", secret: "pw", fields: {}, body: "", otp_uri: null });
  form.values.url = "";
  const out = formToBody(form).body;
  assert.deepEqual(out.fields, {});
  assert.equal(out.otp_uri, null);
});

test("token round-trip", () => {
  const E = { type: "token", secret: "ghp", fields: { service: "github" }, body: "", otp_uri: null };
  const out = formToBody(entryToForm(E));
  assert.deepEqual(out.body, { type: "token", secret: "ghp", fields: { service: "github" }, body: "", otp_uri: null });
});

test("verbatim types use content exactly", () => {
  const pem = "-----BEGIN X-----\r\nAAAA\r\n-----END X-----";
  const out = formToBody(entryToForm({ type: "key", secret: null, fields: {}, body: pem, otp_uri: null, content: pem }));
  assert.deepEqual(out, { kind: "content", content: pem });
});

test("note uses structured body", () => {
  const out = formToBody(entryToForm({ type: "note", secret: null, fields: {}, body: "a : b\n", otp_uri: null }));
  assert.deepEqual(out, { kind: "structured", body: { type: "note", secret: null, fields: {}, body: "a : b\n", otp_uri: null } });
});

test("new form from a type", () => {
  const form = entryToForm({ type: "login" });
  assert.equal(form.type, "login");
  assert.equal(form.values.secret, "");
});

test("validatePath", () => {
  assert.equal(validatePath("web/a b"), null);
  assert.equal(validatePath("notes/ПИН"), null);
  for (const bad of ["", "/", "a//b", ".git/x", "a/.gpg-id", "a/\\b", "a\u0000b"]) {
    assert.equal(typeof validatePath(bad), "string", bad);
  }
});

test("suggestPath", () => {
  assert.equal(suggestPath("login", { url: "https://github.com/login", login: "pavel" }), "web/github.com/pavel");
  assert.equal(suggestPath("login", { url: "github.com" }), "web/github.com/login");
  assert.equal(suggestPath("login", { url: "" }), "");
  assert.equal(suggestPath("token", { service: "x" }), "");
});

test("verbatim CRLF survives a textarea round-trip (textarea normalises to LF)", () => {
  const pem = "-----BEGIN X-----\r\nAAAA\r\n-----END X-----";
  const form = entryToForm({ type: "key", secret: null, fields: {}, body: pem, otp_uri: null, content: pem });
  form.values.body = pem.replace(/\r\n/g, "\n"); // what the browser hands back unchanged
  assert.deepEqual(formToBody(form), { kind: "content", content: pem });
  form.values.body = "-----BEGIN X-----\nBBBB\n-----END X-----"; // edited: keep CRLF style
  assert.equal(formToBody(form).content, "-----BEGIN X-----\r\nBBBB\r\n-----END X-----");
});

test("verbatim LF content stays LF", () => {
  const env = "A=1\nB=2\n";
  const form = entryToForm({ type: "env", secret: null, fields: {}, body: env, otp_uri: null, content: env });
  form.values.body = "A=1\nB=3\n";
  assert.equal(formToBody(form).content, "A=1\nB=3\n");
});

import { isUnchanged, normalizePath, validateExtraKey } from "../passvault/static/js/forms.js";

test("normalizePath strips slashes and .gpg", () => {
  assert.equal(normalizePath("/web/foo.gpg/"), "web/foo");
  assert.equal(normalizePath("web/foo"), "web/foo");
});

test("validateExtraKey", () => {
  assert.equal(validateExtraKey("api.key-1", "login", []), null);
  for (const [k, others] of [["API key", []], ["2fa", []], ["", []], ["login", []], ["url", []],
                             ["type", []], ["x", ["x"]], ["secret", []], ["body", []]]) {
    assert.equal(typeof validateExtraKey(k, "login", others), "string", k);
  }
});

test("isUnchanged detects untouched forms, incl. entries serialize would rewrite", () => {
  for (const entry of [
    { type: "login", secret: "pw", fields: { login: "bob" }, body: "", otp_uri: "otpauth://totp/x?secret=AA", content: "pw\notpauth://totp/x?secret=AA\nlogin: bob\n" },
    { type: "login", secret: "pw", fields: {}, body: "", otp_uri: null, content: "pw" },
    { type: "note", secret: null, fields: {}, body: "a\r\nb\r\n", otp_uri: null, content: "type: note\r\na\r\nb\r\n" },
  ]) {
    const form = entryToForm(entry);
    assert.equal(isUnchanged(entry, form), true);
    form.values.secret = "changed";
    form.values.body = form.values.body + "x";
    assert.equal(isUnchanged(entry, form), false);
  }
});

test("isUnchanged tolerates textarea LF normalisation", () => {
  const entry = { type: "note", secret: null, fields: {}, body: "a\r\nb\r\n", otp_uri: null, content: "type: note\r\na\r\nb\r\n" };
  const form = entryToForm(entry);
  form.values.body = "a\nb\n";
  assert.equal(isUnchanged(entry, form), true);
});
