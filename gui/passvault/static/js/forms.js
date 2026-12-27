// Entry types, form templates and conversion between API entries and forms.

export const TYPES = ["login", "token", "note", "key", "env", "config", "file"];
export const VERBATIM = new Set(["key", "env", "config"]);

const notes = (label = "Notes") => ({ name: "body", label, kind: "multiline" });
export const TEMPLATES = {
  login: [
    { name: "secret", label: "Password", kind: "secret" },
    { name: "login", label: "Username", kind: "text" },
    { name: "url", label: "URL", kind: "url" },
    { name: "otp_uri", label: "2FA (otpauth://)", kind: "secret" },
    notes(),
  ],
  token: [
    { name: "secret", label: "Token", kind: "secret" },
    { name: "service", label: "Service", kind: "text" },
    { name: "scope", label: "Scope", kind: "text" },
    { name: "expires", label: "Expires", kind: "text" },
    notes(),
  ],
  note: [notes("Note")],
  key: [notes("Content")],
  env: [notes("Content")],
  config: [notes("Content")],
  file: [],
};

const SPECIAL = new Set(["secret", "body", "otp_uri"]);
const fieldNames = (type) => (TEMPLATES[type] || []).map((f) => f.name).filter((n) => !SPECIAL.has(n));

export function entryToForm(entry) {
  const type = entry.type;
  const fields = entry.fields || {};
  const names = new Set(fieldNames(type));
  const values = { secret: entry.secret ?? "", body: entry.body ?? "", otp_uri: entry.otp_uri ?? "" };
  for (const n of names) values[n] = fields[n] ?? "";
  return {
    type,
    values,
    extraFields: Object.entries(fields).filter(([k]) => !names.has(k)),
    order: Object.keys(fields),
    // Original verbatim text: browsers normalise <textarea> line breaks to LF.
    original: VERBATIM.has(type) ? entry.content ?? entry.body ?? "" : null,
    // OTP line of a type whose template has no 2FA row: carried through untouched.
    otpPassthrough: TEMPLATES[type]?.some((f) => f.name === "otp_uri") ? null : entry.otp_uri ?? null,
  };
}

export function formToBody(form) {
  const { type, values } = form;
  if (VERBATIM.has(type)) return { kind: "content", content: restoreLineEndings(form.original ?? "", values.body) };
  if (type === "note") {
    return { kind: "structured", body: { type, secret: null, fields: {}, body: values.body, otp_uri: null } };
  }
  const names = fieldNames(type);
  const extras = new Map(form.extraFields.filter(([k]) => k));
  const original = new Set(form.order);
  const fields = {};
  const put = (k, v) => { if (!(k in fields)) fields[k] = v; };
  for (const k of form.order) {
    if (names.includes(k)) put(k, values[k] ?? "");
    else if (extras.has(k)) put(k, extras.get(k));
  }
  for (const k of names) if (!original.has(k) && values[k]) put(k, values[k]);
  for (const [k, v] of extras) put(k, v);
  const otp = TEMPLATES[type].some((f) => f.name === "otp_uri") ? values.otp_uri || null : form.otpPassthrough;
  return { kind: "structured", body: { type, secret: values.secret, fields, body: values.body, otp_uri: otp } };
}

// If the original used CRLF throughout, give the edited text CRLF too; an
// unchanged edit returns the original byte-for-byte.
export function restoreLineEndings(original, edited) {
  if (!original.includes("\r\n")) return edited;
  if (edited === original.replace(/\r\n/g, "\n")) return original;
  const allCrlf = !/(^|[^\r])\n/.test(original);
  return allCrlf ? edited.replace(/\r?\n/g, "\r\n") : edited;
}

export function validatePath(path) {
  if (path.includes("\u0000") || path.includes("\\")) return "Path must not contain \\ or NUL";
  let p = path.replace(/^\/+|\/+$/g, "");
  if (p.endsWith(".gpg")) p = p.slice(0, -4);
  if (!p) return "Path is empty";
  for (const seg of p.split("/")) {
    if (!seg) return "Path has an empty folder name (//)";
    if (seg.startsWith(".")) return "Folder and entry names must not start with '.'";
  }
  return null;
}

export function suggestPath(type, values) {
  if (type !== "login" || !values.url) return "";
  let host;
  try {
    host = new URL(values.url.includes("://") ? values.url : "https://" + values.url).hostname;
  } catch {
    return "";
  }
  return host ? `web/${host}/${values.login || "login"}` : "";
}

export function normalizePath(path) {
  let p = path.replace(/^\/+|\/+$/g, "");
  if (p.endsWith(".gpg")) p = p.slice(0, -4);
  return p;
}

const KEY_RE = /^[A-Za-z][\w.-]*$/;

// Extra-field keys must survive a re-parse and must not shadow template fields.
export function validateExtraKey(key, type, otherKeys) {
  if (!KEY_RE.test(key)) return `"${key}": keys start with a letter and use letters, digits, _ . -`;
  const reserved = new Set(["type", ...SPECIAL, ...(TEMPLATES[type] || []).map((f) => f.name)]);
  if (reserved.has(key)) return `"${key}" is already a field of this entry type`;
  if (otherKeys.includes(key)) return `"${key}" is used twice`;
  return null;
}

// True when saving the form would not change anything the user can see:
// then the editor skips the save, so unchanged entries keep their exact bytes.
export function isUnchanged(entry, form) {
  const norm = (o) => JSON.stringify(o, (_k, v) => (typeof v === "string" ? v.replace(/\r\n?/g, "\n") : v));
  return norm(formToBody(form)) === norm(formToBody(entryToForm(entry)));
}
