// Import view: choose a source, review the proposals, import, then optionally
// shred verified originals. Values only reach the DOM via textContent/value.

import { commitItems, initialRows, offersOverwrite, rowProblems, sections, shreddable } from "./importer.js";

const MASK = "••••••••••••";
const TYPES = ["login", "token", "note", "key", "env", "config"];
const SECTION_TITLES = {
  found: "Recognised",
  unknown: "Not recognised: tick only what you want to keep",
  project: "Project files (code, docs, build files)",
};

// ctx: { api, el, guarded, setStatus, confirmDialog, existingPaths: () => Set, afterImport: async () => {} }
export function renderImport(pane, ctx) {
  const { el } = ctx;
  let source = "folder";
  const pathInput = el("input", { type: "text", spellcheck: "false", placeholder: "~/projects/devopsbot" });
  const hint = el("p", { class: "meta" });
  const scanBtn = el("button", { type: "submit", class: "suggested", text: "Scan" });
  const review = el("div", { class: "import-review" });

  function setSource(s) {
    source = s;
    pathInput.placeholder = s === "folder" ? "~/projects/devopsbot" : "~/Downloads/Chrome Passwords.csv";
    hint.textContent = s === "folder"
      ? "Every file is classified; nothing is written until you review the list and press Import."
      : "In Chrome: Settings › Passwords › Export passwords. Entries go to web/<site>/<username>.";
  }
  const radio = (value, label) => el("label", { class: "check" },
    el("input", { type: "radio", name: "import-source", value, checked: value === source,
                  onchange: () => setSource(value) }), " ", label);

  const form = el("form", { class: "import-source", onsubmit: async (ev) => {
    ev.preventDefault();
    const where = pathInput.value.trim();
    if (!where) return pathInput.focus();
    scanBtn.disabled = true;
    ctx.setStatus(source === "folder" ? "Scanning…" : "Reading CSV…");
    const data = await ctx.guarded(() => (source === "folder" ? ctx.api.importScan(where) : ctx.api.importChrome(where)));
    scanBtn.disabled = false;
    if (data) {
      ctx.setStatus(`${data.candidates.length} candidates found`, "ok");
      renderReview(review, data, ctx);
    }
  } },
  el("div", { class: "radios" }, radio("folder", "Folder of credential files"), radio("chrome", "Chrome password export (CSV)")),
  el("div", { class: "row" }, pathInput, scanBtn),
  hint);

  setSource("folder");
  pane.replaceChildren(el("h2", { text: "Import" }), form, review);
  pathInput.focus();
}

function maskedPreview(ctx, text) {
  const { el } = ctx;
  const pre = el("pre", { class: "import-preview", text: MASK });
  let shown = false;
  const btn = el("button", { type: "button", class: "small", text: "Show", onclick: () => {
    shown = !shown;
    pre.textContent = shown ? text : MASK;
    btn.textContent = shown ? "Hide" : "Show";
  } });
  return [btn, pre];
}

function renderReview(box, data, ctx) {
  const { el } = ctx;
  const rows = initialRows(data.candidates);
  const byId = new Map(rows.map((r) => [r.id, r]));
  const problemEls = new Map();
  const importBtn = el("button", { type: "button", class: "suggested" });
  const summary = el("p", { class: "meta" });

  function refresh() {
    const problems = rowProblems(rows, ctx.existingPaths());
    for (const [id, pEl] of problemEls) pEl.textContent = problems.get(id) || "";
    const n = rows.filter((r) => r.selected).length;
    importBtn.textContent = `Import ${n} selected`;
    importBtn.disabled = n === 0 || problems.size > 0;
    summary.textContent = problems.size ? `${problems.size} row(s) need attention before importing.` : "";
  }

  function rowEl(r) {
    const problem = el("p", { class: "error-text" });
    problemEls.set(r.id, problem);
    const path = el("input", { type: "text", spellcheck: "false", value: r.path, "aria-label": `Vault path for ${r.source}`,
                               oninput: () => { r.path = path.value; refresh(); } });
    const type = el("select", { "aria-label": `Type for ${r.source}`, disabled: r.type_locked || r.split,
                                onchange: () => { r.type = type.value; } },
      ...TYPES.map((t) => el("option", { value: t, text: t, selected: t === r.type })));
    const extras = [];
    if (offersOverwrite(r, ctx.existingPaths())) {
      extras.push(el("label", { class: "check" }, el("input", { type: "checkbox",
        onchange: (ev) => { r.overwrite = ev.target.checked; refresh(); } }), " Overwrite existing"));
    }
    const accountBox = el("div", { class: "import-accounts", hidden: !r.split });
    if (r.accounts.length) {
      r.accounts.forEach((a, i) => {
        const inp = el("input", { type: "text", spellcheck: "false", value: r.accountPaths[i],
                                  "aria-label": `Account ${i + 1} path`,
                                  oninput: () => { r.accountPaths[i] = inp.value; refresh(); } });
        accountBox.append(el("div", { class: "row" }, inp, ...maskedPreview(ctx, a.preview)));
      });
      extras.push(el("label", { class: "check" }, el("input", { type: "checkbox", checked: r.split, onchange: (ev) => {
        r.split = ev.target.checked;
        accountBox.hidden = !r.split;
        path.disabled = r.split;
        type.disabled = r.type_locked || r.split;
        refresh();
      } }), ` Split into ${r.accounts.length} logins`));
    }
    path.disabled = r.split;
    const meta = [r.kind, r.reason].filter(Boolean).join(" · ");
    return el("li", { class: "import-row" },
      el("div", { class: "row" },
        el("label", { class: "check source" }, el("input", { type: "checkbox", checked: r.selected,
          onchange: (ev) => { r.selected = ev.target.checked; refresh(); } }), " ", el("span", { class: "mono", text: r.source })),
        el("span", { class: "meta", text: meta })),
      el("div", { class: "row" }, type, path, ...extras),
      r.preview ? el("div", { class: "row" }, ...maskedPreview(ctx, r.preview)) : null,
      accountBox,
      problem);
  }

  const parts = [];
  for (const s of sections(rows)) {
    const list = el("ul", { class: "import-list" });
    const title = `${SECTION_TITLES[s.key]} (${s.rows.length})`;
    if (s.key === "project") {
      // Built on first open: a code folder can hold thousands of files.
      const det = el("details", {}, el("summary", { text: title }), list);
      det.addEventListener("toggle", () => {
        if (det.open && !list.childElementCount) { list.append(...s.rows.map(rowEl)); refresh(); }
      });
      parts.push(det);
    } else {
      list.append(...s.rows.map(rowEl));
      parts.push(el("h3", { text: title }), list);
    }
  }
  if (data.skipped?.length) {
    parts.push(el("details", {}, el("summary", { text: `Not read (${data.skipped.length}): folders, binaries, large files` }),
      el("ul", { class: "import-skipped" }, ...data.skipped.map((s) => el("li", {}, el("span", { class: "mono", text: s.source }), ` (${s.reason})`)))));
  }

  importBtn.addEventListener("click", async () => {
    importBtn.disabled = true;
    ctx.setStatus("Importing and verifying…");
    let results;
    try {
      results = (await ctx.api.importCommit(data.session, commitItems(rows))).results;
    } catch (err) {
      if (err.data?.problems) {
        for (const p of err.data.problems) { const e = problemEls.get(p.id); if (e) e.textContent = `${p.path ?? ""} ${p.problem}`.trim(); }
        ctx.setStatus("Nothing was imported: fix the marked rows.", "error");
      } else {
        await ctx.guarded(() => Promise.reject(err));
      }
      refresh();
      return;
    }
    await ctx.afterImport();
    renderResults(box, data, results, byId, ctx);
  });

  box.replaceChildren(...parts, el("div", { class: "actions" }, importBtn), summary);
  refresh();
}

function renderResults(box, data, results, byId, ctx) {
  const { el } = ctx;
  const bad = results.filter((r) => !r.ok);
  ctx.setStatus(bad.length ? `${bad.length} entr${bad.length === 1 ? "y" : "ies"} failed verification` :
    `Imported and verified ${results.length} entr${results.length === 1 ? "y" : "ies"}`, bad.length ? "error" : "ok");
  const list = el("ul", { class: "import-results" }, ...results.map((r) => el("li", { class: r.ok ? "ok" : "failed" },
    r.ok ? "✓ " : "✗ ", el("span", { class: "mono", text: r.path }), r.ok ? "" : ` (${r.error})`)));
  const parts = [el("h3", { text: "Result" }), list];

  const ids = shreddable(data.source, results);
  if (ids.length) {
    const checks = new Map();
    const label = (id) => (id === "csv" ? data.csv : `${data.root}/${byId.get(id).source}`);
    const shredList = el("ul", { class: "import-list" }, ...ids.map((id) => {
      const cb = el("input", { type: "checkbox" });
      checks.set(id, cb);
      return el("li", {}, el("label", { class: "check" }, cb, " ", el("span", { class: "mono", text: label(id) })));
    }));
    const unimported = data.source === "chrome" ? data.candidates.length - results.length : 0;
    const shredBtn = el("button", { type: "button", class: "destructive", text: "Shred selected originals", onclick: async () => {
      const chosen = ids.filter((id) => checks.get(id).checked);
      if (!chosen.length) return;
      const warn = unimported > 0 ? ` ${unimported} row(s) of the CSV were not imported and will be lost.` : "";
      if (!(await ctx.confirmDialog("Shred originals?",
        `Overwrite and delete ${chosen.length} file(s)? Their entries were read back from the vault and match.${warn} This cannot be undone.`,
        "Shred"))) return;
      const out = await ctx.guarded(() => ctx.api.importShred(data.session, chosen));
      if (!out) return;
      for (const id of out.shredded) checks.get(id).closest("li").remove();
      ctx.setStatus(out.failed.length ? `Not shredded: ${out.failed.map((f) => `${label(f.id)} (${f.error})`).join(", ")}`
        : `Shredded ${out.shredded.length} file(s)`, out.failed.length ? "error" : "ok");
    } });
    parts.push(el("h3", { text: "Shred originals (optional)" }),
      el("p", { class: "meta", text: "Only originals whose entries were verified are listed. Nothing is selected by default." }),
      shredList, el("div", { class: "actions" }, shredBtn));
  }
  box.replaceChildren(...parts);
}
