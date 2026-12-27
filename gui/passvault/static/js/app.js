// Passvault browser UI: thin DOM layer over api.js, tree.js, forms.js, clipboard.js.
// Entry data only ever reaches the DOM through textContent / value / attributes.

import { ApiError, connect, fileUrl } from "./api.js";
import { buildTree, filterItems } from "./tree.js";
import {
  TEMPLATES, TYPES, VERBATIM, entryToForm, formToBody, isUnchanged, normalizePath, suggestPath,
  validateExtraKey, validatePath,
} from "./forms.js";
import { copyWithClear } from "./clipboard.js";
import { renderImport } from "./import-view.js";

const $ = (id) => document.getElementById(id);
const MASK = "••••••••••••";

const state = {
  api: null,
  items: [],
  selected: null,        // path of the entry shown in the pane
  open: new Set(),       // expanded folder paths
  clearSeconds: 45,
  otpTimer: null,
  highlight: -1,         // keyboard highlight in the flat search list
  visible: [],           // items currently listed (search mode)
  seq: 0,                // bumps on every navigation; stale async results are dropped
  dirty: false,          // the editor has unsaved changes
};

async function canLeave() {
  if (!state.dirty) return true;
  if (!(await confirmDialog("Discard changes?", "The entry you are editing has unsaved changes.", "Discard"))) return false;
  state.dirty = false;
  return true;
}

async function navigate(item) {
  if (await canLeave()) await openItem(item);
}

// -- tiny DOM helper ---------------------------------------------------------
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "text") node.textContent = v;
    else if (k === "class") node.className = v;
    else if (k === "value") node.value = v; // property: an attribute would not fill a <textarea>
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k in node && typeof v !== "string") node[k] = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function setStatus(text, kind = "") {
  const s = $("status");
  s.textContent = text;
  s.className = "status " + kind;
}

function handleError(err) {
  if (err instanceof ApiError && (err.code === "unauthorized" || err.code === "offline")) {
    $("banner").hidden = false;
    setStatus("passvault stopped. Unsaved edits stay on this page.", "error");
    return;
  }
  const msg = err instanceof ApiError ? err.detail || err.code.replace(/_/g, " ") : String(err);
  setStatus(msg, "error");
}

async function guarded(fn) {
  try {
    return await fn();
  } catch (err) {
    handleError(err);
    return undefined;
  }
}

function stopOtp() {
  if (state.otpTimer) clearInterval(state.otpTimer);
  state.otpTimer = null;
}

async function copy(text, what = "Copied") {
  try {
    await copyWithClear(text, state.clearSeconds, {
      clipboard: navigator.clipboard,
      setTimeout: window.setTimeout.bind(window),
      clearTimeout: window.clearTimeout.bind(window),
    });
    setStatus(`${what}, clears in ${state.clearSeconds} s`, "ok");
  } catch {
    setStatus("The browser refused clipboard access", "error");
  }
}

// -- sidebar -----------------------------------------------------------------
async function refreshItems() {
  state.items = await state.api.items();
  renderTree();
}

function itemButton(item, label, depthClass = "") {
  return el("button", {
    type: "button",
    class: [depthClass, "kind-" + item.kind, item.path === state.selected ? "selected" : ""].join(" ").trim(),
    title: item.path,
    text: label,
    onclick: () => navigate(item),
  });
}

function renderTree() {
  const tree = $("tree");
  const query = $("search").value;
  if (query.trim()) {
    state.visible = filterItems(state.items, query);
    if (state.highlight >= state.visible.length) state.highlight = state.visible.length - 1;
    tree.replaceChildren(...state.visible.map((item, i) => {
      const b = itemButton(item, item.path);
      if (i === state.highlight) b.classList.add("highlight");
      return el("li", {}, b);
    }));
    if (!state.visible.length) tree.replaceChildren(el("li", { class: "empty", text: "No matches" }));
    return;
  }
  state.visible = [];
  state.highlight = -1;
  const build = (node) => [...node.children.values()].map((child) => {
    const li = el("li");
    if (child.item) li.append(itemButton(child.item, child.name));
    if (child.children.size) {
      const isOpen = state.open.has(child.path);
      li.append(el("button", {
        type: "button",
        class: "folder",
        text: (isOpen ? "▾ " : "▸ ") + child.name,
        onclick: () => {
          if (isOpen) state.open.delete(child.path); else state.open.add(child.path);
          renderTree();
        },
      }));
      if (isOpen) li.append(el("ul", {}, build(child)));
    }
    return li;
  });
  const nodes = build(buildTree(state.items));
  tree.replaceChildren(...(nodes.length ? nodes : [el("li", { class: "empty", text: "The store is empty" })]));
}

function revealInTree(path) {
  const parts = path.split("/");
  for (let i = 1; i < parts.length; i++) state.open.add(parts.slice(0, i).join("/"));
}

// -- history -----------------------------------------------------------------
async function refreshHistory() {
  const commits = await state.api.log(20);
  $("history").replaceChildren(...commits.map((c) => {
    const d = new Date(c.date);
    return el("li", {},
      el("time", { datetime: c.date, text: isNaN(d) ? c.date : d.toLocaleString() }),
      el("span", { class: "msg", text: c.message }));
  }));
}

async function afterChange(path = null) {
  await refreshItems();
  await guarded(refreshHistory);
  if (path) {
    revealInTree(path);
    const item = state.items.find((i) => i.path === path);
    if (item) await openItem(item);
    else showEmpty();
  } else {
    showEmpty();
  }
}

// -- viewing -----------------------------------------------------------------
function showEmpty(text = "Select an entry, or create one with + New.") {
  stopOtp();
  state.seq++;
  state.dirty = false;
  state.selected = null;
  $("pane").replaceChildren(el("p", { class: "empty", text }));
  renderTree();
}

async function openItem(item) {
  stopOtp();
  const seq = ++state.seq;
  state.dirty = false;
  state.selected = item.path;
  renderTree();
  if (item.kind === "file") return renderFile(item.path);
  const entry = await guarded(() => state.api.getEntry(item.path));
  if (entry && seq === state.seq) renderView(entry);
}

function secretValue(value, label) {
  const span = el("span", { class: "secret-value", text: MASK });
  let shown = false;
  const toggle = el("button", {
    type: "button", class: "small", text: "Show",
    onclick: () => {
      shown = !shown;
      span.textContent = shown ? value : MASK;
      toggle.textContent = shown ? "Hide" : "Show";
    },
  });
  return [span, toggle, el("button", { type: "button", class: "small", text: "Copy", onclick: () => copy(value, `${label} copied`) })];
}

function downloadText(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: "application/octet-stream" }));
  const a = el("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function header(path, meta) {
  return [el("h2", { text: path }), el("div", { class: "meta", text: meta })];
}

function actions(path, extra = []) {
  return el("div", { class: "actions" },
    ...extra,
    el("button", { type: "button", text: "Move", onclick: () => moveDialog(path) }),
    el("button", { type: "button", class: "destructive", text: "Delete", onclick: () => deleteDialog(path) }));
}

function renderView(entry) {
  const pane = $("pane");
  const name = entry.path.split("/").pop();
  const rows = el("div", { class: "rows" });
  const row = (label, ...value) => rows.append(el("div", { class: "label", text: label }), el("div", { class: "value" }, ...value));

  if (VERBATIM.has(entry.type)) {
    const pre = el("pre", { class: "content", text: MASK });
    let shown = false;
    const toggle = el("button", {
      type: "button", class: "small", text: "Show",
      onclick: () => {
        shown = !shown;
        pre.textContent = shown ? entry.content : MASK;
        toggle.textContent = shown ? "Hide" : "Show";
      },
    });
    row("Content", toggle,
      el("button", { type: "button", class: "small", text: "Copy", onclick: () => copy(entry.content, "Content copied") }),
      el("button", { type: "button", class: "small", text: "Download", onclick: () => downloadText(name, entry.content) }));
    rows.append(el("div"), el("div", { class: "value" }, pre));
  } else {
    const template = TEMPLATES[entry.type] || TEMPLATES.login;
    for (const f of template) {
      if (f.name === "secret" && entry.secret) row(f.label, ...secretValue(entry.secret, f.label));
      else if (f.name === "otp_uri" && entry.otp) row("2FA code", ...otpValue(entry.path));
      else if (f.name === "body" || f.name === "otp_uri" || f.name === "secret") continue;
      else if (entry.fields[f.name]) row(f.label, ...fieldValue(f, entry.fields[f.name]));
    }
    if (entry.otp && !template.some((f) => f.name === "otp_uri")) row("2FA code", ...otpValue(entry.path));
    const known = new Set(template.map((f) => f.name));
    for (const [k, v] of Object.entries(entry.fields)) {
      if (!known.has(k)) row(k, el("span", { text: v }), el("button", { type: "button", class: "small", text: "Copy", onclick: () => copy(v, `${k} copied`) }));
    }
    if (entry.body) row(template.find((f) => f.name === "body")?.label || "Notes", el("div", { class: "body-text", text: entry.body }));
  }

  pane.replaceChildren(
    ...header(entry.path, entry.type),
    rows,
    actions(entry.path, [el("button", { type: "button", class: "suggested", text: "Edit", onclick: () => renderEditor(entryToForm(entry), entry.path, entry) })]),
  );
}

function fieldValue(f, value) {
  const out = [];
  if (f.kind === "url" && /^https?:\/\//i.test(value)) {
    out.push(el("a", { href: value, target: "_blank", rel: "noopener noreferrer", text: value }));
  } else {
    out.push(el("span", { text: value }));
  }
  out.push(el("button", { type: "button", class: "small", text: "Copy", onclick: () => copy(value, `${f.label} copied`) }));
  return out;
}

function otpValue(path) {
  const code = el("span", { class: "otp-code mono", text: "······" });
  const rem = el("span", { class: "otp-remaining" });
  let current = null;
  let remaining = 0;
  const fetchCode = async () => {
    const r = await guarded(() => state.api.otp(path));
    if (!r || state.selected !== path) return;
    current = r.code;
    remaining = r.remaining;
    code.textContent = r.code.replace(/(\d{3})(?=\d)/g, "$1 ");
    rem.textContent = `(${remaining} s)`;
  };
  fetchCode();
  const id = setInterval(() => {
    // Clear THIS interval (not whatever state.otpTimer holds now) when stale.
    if (state.selected !== path || state.otpTimer !== id) return clearInterval(id);
    remaining -= 1;
    if (remaining <= 0) fetchCode();
    else rem.textContent = `(${remaining} s)`;
  }, 1000);
  stopOtp();
  state.otpTimer = id;
  return [code, rem, el("button", { type: "button", class: "small", text: "Copy", onclick: () => current && copy(current, "2FA code copied") })];
}

function renderFile(path) {
  const name = path.split("/").pop();
  const input = el("input", { type: "file", hidden: true });
  input.addEventListener("change", async () => {
    if (!input.files.length) return;
    const r = await guarded(() => state.api.uploadFile(path, input.files[0]));
    if (r) { setStatus(`Replaced ${path}`, "ok"); await guarded(() => afterChange(path)); }
  });
  $("pane").replaceChildren(
    ...header(path, "file"),
    el("div", { class: "rows" },
      el("div", { class: "label", text: "File" }),
      el("div", { class: "value" }, el("span", { text: name }))),
    actions(path, [
      el("a", { href: fileUrl(path), download: name }, el("button", { type: "button", class: "suggested", text: "Download" })),
      el("button", { type: "button", text: "Replace…", onclick: () => input.click() }),
      input,
    ]),
  );
}

// -- editing -----------------------------------------------------------------
function renderEditor(form, existingPath = null, entry = null) {
  stopOtp();
  state.seq++;
  state.dirty = false;
  const isNew = existingPath === null;
  const pane = $("pane");
  const rows = el("div", { class: "rows" });
  const row = (label, ...value) => rows.append(el("div", { class: "label", text: label }), el("div", { class: "value" }, ...value));
  const inputs = {};
  let fileInput = null;

  const pathInput = el("input", { type: "text", spellcheck: "false", value: existingPath ?? "", disabled: !isNew });
  const pathError = el("p", { class: "error-text" });
  let pathTouched = !isNew;
  pathInput.addEventListener("input", () => { pathTouched = true; checkPath(); });
  const checkPath = () => {
    const msg = isNew ? validatePath(pathInput.value) : null;
    pathError.textContent = pathInput.value ? msg || "" : "";
    return msg;
  };

  if (isNew) {
    const select = el("select", {}, ...TYPES.map((t) => el("option", { value: t, text: t, selected: t === form.type })));
    select.addEventListener("change", () => renderEditor(entryToForm({ type: select.value }), null));
    row("Type", select);
  } else {
    row("Type", el("span", { text: form.type }), el("span", { class: "hint", text: "To change the type, create a new entry and delete this one." }));
  }
  row("Path", el("div", { class: "field-row" }, pathInput), pathError);

  if (form.type === "file") {
    fileInput = el("input", { type: "file" });
    fileInput.addEventListener("change", () => {
      if (!pathTouched && fileInput.files.length) pathInput.value = "files/" + fileInput.files[0].name;
      checkPath();
    });
    row("File", fileInput, el("span", { class: "hint", text: "Allowed: .p12 .pfx .jks .der .bin .zip .pdf .png .jpg (max 10 MiB)" }));
  }

  for (const f of TEMPLATES[form.type] || []) {
    const value = form.values[f.name] ?? "";
    let input;
    if (f.kind === "multiline") {
      input = el("textarea", { spellcheck: "false", value, class: VERBATIM.has(form.type) ? "mono" : "" });
      row(f.label, input);
    } else if (f.kind === "secret") {
      input = el("input", { type: "password", spellcheck: "false", autocomplete: "off", value, class: "mono" });
      const show = el("button", {
        type: "button", class: "small", text: "Show",
        onclick: () => {
          input.type = input.type === "password" ? "text" : "password";
          show.textContent = input.type === "password" ? "Show" : "Hide";
        },
      });
      const buttons = [show];
      if (f.name === "secret") {
        buttons.push(el("button", { type: "button", class: "small", text: "Generate…", onclick: () => generateDialog((pw) => { input.value = pw; state.dirty = true; }) }));
      }
      row(f.label, el("div", { class: "field-row" }, input, ...buttons));
    } else {
      input = el("input", { type: "text", spellcheck: "false", value });
      row(f.label, input);
    }
    inputs[f.name] = input;
    if (isNew && (f.name === "url" || f.name === "login")) {
      input.addEventListener("input", () => {
        if (pathTouched) return;
        pathInput.value = suggestPath(form.type, { url: inputs.url?.value, login: inputs.login?.value });
        checkPath();
      });
    }
  }

  const extraBox = el("div", { class: "extras" });
  const extraRows = [];
  const addExtra = (k = "", v = "") => {
    const key = el("input", { type: "text", spellcheck: "false", value: k, placeholder: "key" });
    const val = el("input", { type: "text", spellcheck: "false", value: v, placeholder: "value" });
    const line = el("div", { class: "extra" }, key, val);
    const rec = { key, val, line };
    line.append(el("button", {
      type: "button", class: "small", text: "Remove",
      onclick: () => { extraRows.splice(extraRows.indexOf(rec), 1); line.remove(); },
    }));
    extraRows.push(rec);
    extraBox.append(line);
  };
  if (!VERBATIM.has(form.type) && form.type !== "note" && form.type !== "file") {
    for (const [k, v] of form.extraFields) addExtra(k, v);
    row("Other fields", el("div", {}, extraBox, el("button", { type: "button", class: "small", text: "+ Field", onclick: () => addExtra() })));
  }

  const save = el("button", { type: "button", class: "suggested", text: "Save" });
  save.addEventListener("click", async () => {
    const path = isNew ? normalizePath(pathInput.value) : existingPath;
    const msg = isNew ? validatePath(path) : null;
    if (msg) { pathError.textContent = msg; pathInput.focus(); return; }
    if (isNew && state.items.some((i) => i.path === path)) {
      if (!(await confirmDialog("Overwrite?", `${path} already exists. Replace it?`, "Overwrite"))) return;
    }
    save.disabled = true;
    try {
      if (form.type === "file") {
        if (!fileInput.files.length) { setStatus("Choose a file first", "error"); return; }
        await state.api.uploadFile(path, fileInput.files[0]);
      } else {
        for (const [name, input] of Object.entries(inputs)) form.values[name] = input.value;
        form.extraFields = extraRows.map((r) => [r.key.value.trim(), r.val.value]);
        const keys = form.extraFields.map(([k]) => k);
        const keyError = keys.map((k, i) => validateExtraKey(k, form.type, keys.slice(0, i))).find(Boolean);
        if (keyError) { setStatus(keyError, "error"); return; }
        if (entry && isUnchanged(entry, form)) {
          // Nothing to save: keep the entry's exact bytes and skip a pointless commit.
          setStatus("No changes");
          state.dirty = false;
          renderView(entry);
          return;
        }
        const out = formToBody(form);
        if (out.kind === "content") await state.api.saveContent(path, out.content);
        else await state.api.saveStructured(path, out.body);
      }
      state.dirty = false;
      setStatus(`Saved ${path}`, "ok");
      await afterChange(path);
    } catch (err) {
      handleError(err); // the editor stays on screen with everything typed
    } finally {
      save.disabled = false;
    }
  });

  const cancel = el("button", {
    type: "button", text: "Cancel",
    onclick: () => {
      state.dirty = false;
      const item = existingPath && state.items.find((i) => i.path === existingPath);
      if (item) openItem(item); else showEmpty();
    },
  });

  const editor = el("div", { class: "editor" }, rows);
  editor.addEventListener("input", () => { state.dirty = true; });
  pane.replaceChildren(
    ...header(isNew ? "New entry" : existingPath, isNew ? "" : "editing"),
    editor,
    el("div", { class: "actions" }, save, cancel),
  );
  (isNew ? pathInput : inputs.secret || inputs.body || pathInput)?.focus();
}

// -- dialogs -----------------------------------------------------------------
function confirmDialog(title, text, okLabel = "OK") {
  const d = $("confirm-dialog");
  $("confirm-title").textContent = title;
  $("confirm-text").textContent = text;
  $("confirm-ok").textContent = okLabel;
  d.returnValue = "";
  d.showModal();
  return new Promise((resolve) => d.addEventListener("close", () => resolve(d.returnValue === "ok"), { once: true }));
}

async function deleteDialog(path) {
  if (!(await confirmDialog("Delete entry?", `Delete ${path}? It stays in git history.`, "Delete"))) return;
  await guarded(async () => {
    await state.api.remove(path);
    setStatus(`Deleted ${path}`, "ok");
    await afterChange(null);
  });
}

function moveDialog(path) {
  const d = $("move-dialog");
  const input = $("move-path");
  const err = $("move-error");
  input.value = path;
  err.textContent = "";
  d.returnValue = "";
  d.showModal();
  input.select();
  d.addEventListener("close", async () => {
    if (d.returnValue !== "move") return;
    const to = normalizePath(input.value);
    const msg = validatePath(to);
    if (msg) { setStatus(msg, "error"); return; }
    if (to === path) return;
    if (state.items.some((i) => i.path.startsWith(to + "/"))) {
      setStatus(`${to} is a folder: give the full new path, e.g. ${to}/${path.split("/").pop()}`, "error");
      return;
    }
    if (state.items.some((i) => i.path === to) &&
        !(await confirmDialog("Overwrite?", `${to} already exists. Replace it?`, "Overwrite"))) return;
    await guarded(async () => {
      await state.api.move(path, to);
      setStatus(`Moved to ${to}`, "ok");
      await afterChange(to);
    });
  }, { once: true });
}

function generateDialog(onUse) {
  const d = $("gen-dialog");
  const length = $("gen-length");
  const symbols = $("gen-symbols");
  const preview = $("gen-preview");
  let value = "";
  const regen = async () => {
    const n = Number(length.value);
    if (!Number.isInteger(n) || n < 8 || n > 256) { preview.textContent = "Length must be 8–256"; value = ""; return; }
    const r = await guarded(() => state.api.generate({ length: n, symbols: symbols.checked }));
    if (r) { value = r.password; preview.textContent = value; }
  };
  const again = $("gen-again");
  const onAgain = () => regen();
  again.addEventListener("click", onAgain);
  length.addEventListener("change", onAgain);
  symbols.addEventListener("change", onAgain);
  d.returnValue = "";
  d.showModal();
  regen();
  d.addEventListener("close", () => {
    again.removeEventListener("click", onAgain);
    length.removeEventListener("change", onAgain);
    symbols.removeEventListener("change", onAgain);
    preview.textContent = "";
    if (d.returnValue === "use" && value) onUse(value);
  }, { once: true });
}

// -- top bar -----------------------------------------------------------------
async function sync() {
  const btn = $("sync-btn");
  btn.disabled = true;
  setStatus("Syncing…");
  try {
    const r = await state.api.sync();
    setStatus(r.detail, r.ok ? "ok" : "error");
    await refreshItems();
    await guarded(refreshHistory);
  } catch (err) {
    handleError(err);
  } finally {
    btn.disabled = false;
  }
}

function onSearchKey(ev) {
  if (ev.key === "Escape") {
    ev.target.value = "";
    renderTree();
    return;
  }
  if (!state.visible.length) return;
  if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
    ev.preventDefault();
    const step = ev.key === "ArrowDown" ? 1 : -1;
    state.highlight = Math.max(0, Math.min(state.visible.length - 1, state.highlight + step));
    renderTree();
  } else if (ev.key === "Enter") {
    const item = state.visible[Math.max(0, state.highlight)];
    if (item) navigate(item);
  }
}

async function init() {
  $("search").addEventListener("input", () => { state.highlight = -1; renderTree(); });
  $("search").addEventListener("keydown", onSearchKey);
  $("new-btn").addEventListener("click", async () => {
    if (!(await canLeave())) return;
    state.selected = null;
    renderTree();
    renderEditor(entryToForm({ type: "login" }), null);
  });
  $("sync-btn").addEventListener("click", sync);
  $("import-btn").addEventListener("click", async () => {
    if (!(await canLeave())) return;
    stopOtp();
    state.seq++;
    state.selected = null;
    renderTree();
    renderImport($("pane"), {
      api: state.api, el, guarded, setStatus, confirmDialog,
      existingPaths: () => new Set(state.items.map((i) => i.path)),
      afterImport: async () => { await guarded(refreshItems); await guarded(refreshHistory); },
    });
  });
  // Cancel buttons are type=button so Enter submits the dialog's main action.
  for (const b of document.querySelectorAll("dialog .cancel")) {
    b.addEventListener("click", () => b.closest("dialog").close("cancel"));
  }
  window.addEventListener("beforeunload", (ev) => {
    if (state.dirty) ev.preventDefault();
  });
  document.addEventListener("keydown", (ev) => {
    const tag = document.activeElement?.tagName;
    if (ev.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(tag) && !document.querySelector("dialog[open]")) {
      ev.preventDefault();
      $("search").focus();
    }
  });

  await guarded(async () => {
    state.api = await connect(window.fetch.bind(window));
    const health = await state.api.health();
    state.clearSeconds = health.clipboard_clear_seconds;
    await refreshItems();
    setStatus(`${state.items.length} entries · ${health.store}`);
    await guarded(refreshHistory);
  });
}

init();
