// Pure logic of the import review: rows from the server's proposals, checks
// before commit, the commit request, and which originals may be shredded.

import { normalizePath, validatePath } from "./forms.js";

export function initialRows(candidates) {
  return candidates.map((c) => ({
    ...c,
    selected: c.action === "import",
    overwrite: false,
    split: c.kind === "multi" && c.accounts.length > 0,
    accountPaths: c.accounts.map((a) => a.path),
  }));
}

function targets(row) {
  return row.split ? row.accountPaths : [row.path];
}

// Map of row id -> first problem, for selected rows only.
export function rowProblems(rows, existing) {
  const problems = new Map();
  const owners = new Map(); // normalised path -> ids using it
  for (const r of rows.filter((x) => x.selected)) {
    for (const raw of targets(r)) {
      const p = normalizePath(raw.trim());
      if (!owners.has(p)) owners.set(p, new Set());
      owners.get(p).add(r.id);
    }
  }
  for (const r of rows.filter((x) => x.selected)) {
    for (const raw of targets(r)) {
      const err = validatePath(raw.trim());
      const p = normalizePath(raw.trim());
      let msg = null;
      if (err) msg = err;
      else if (owners.get(p).size > 1 || targets(r).filter((t) => normalizePath(t.trim()) === p).length > 1)
        msg = `${p} is used twice`;
      else if (existing.has(p) && !r.overwrite) msg = `${p} is already in the vault: tick Overwrite or rename`;
      if (msg) {
        problems.set(r.id, msg);
        break;
      }
    }
  }
  return problems;
}

export function commitItems(rows) {
  return rows.filter((r) => r.selected).map((r) => ({
    id: r.id,
    path: normalizePath(r.path.trim()),
    type: r.type,
    overwrite: r.overwrite,
    split: r.split,
    account_paths: r.split ? r.accountPaths.map((p) => normalizePath(p.trim())) : [],
  }));
}

export function sections(rows) {
  const key = (r) => (r.kind === "project" ? "project" : r.kind === "unknown" || r.kind === "config" ? "unknown" : "found");
  return ["found", "unknown", "project"]
    .map((k) => ({ key: k, rows: rows.filter((r) => key(r) === k) }))
    .filter((s) => s.rows.length > 0);
}

export function shreddable(source, results) {
  const ok = new Map();
  for (const r of results) ok.set(r.id, (ok.get(r.id) ?? true) && r.ok);
  if (source === "chrome") return results.length > 0 && [...ok.values()].every(Boolean) ? ["csv"] : [];
  return [...ok].filter(([, v]) => v).map(([id]) => id);
}

export function offersOverwrite(row, existing) {
  return row.exists || row.accounts.some((a) => existing.has(a.path));
}
