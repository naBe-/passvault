// Client for the local passvault /api/v1. Entry paths travel as ONE
// percent-encoded URL segment, so "web/x" becomes "web%2Fx".

export class ApiError extends Error {
  constructor(status, code, detail = null, data = null) {
    super(detail || code);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.data = data;
  }
}

export function entryUrl(path, action = null) {
  return "/api/v1/entries/" + encodeURIComponent(path) + (action ? "/" + action : "");
}

export function fileUrl(path) {
  return "/api/v1/files/" + encodeURIComponent(path);
}

export function createApi({ fetch, csrf }) {
  async function call(method, url, { json, raw } = {}) {
    const init = { method, headers: {}, credentials: "same-origin" };
    if (method !== "GET") init.headers["X-CSRF-Token"] = csrf;
    if (json !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(json);
    } else if (raw !== undefined) {
      init.body = raw;
    }
    let res;
    try {
      res = await fetch(url, init);
    } catch {
      throw new ApiError(0, "offline");
    }
    if (res.status === 204) return undefined;
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (!res.ok) {
      throw new ApiError(res.status, data?.error ?? "http_" + res.status, data?.detail ?? null, data);
    }
    return data;
  }

  return {
    session: () => call("GET", "/api/v1/session"),
    health: () => call("GET", "/api/v1/health"),
    items: async () => (await call("GET", "/api/v1/items")).items,
    getEntry: (path) => call("GET", entryUrl(path)),
    saveStructured: (path, body) => call("PUT", entryUrl(path), { json: body }),
    saveContent: (path, content) => call("PUT", entryUrl(path), { json: { content } }),
    move: (path, to) => call("POST", entryUrl(path, "move"), { json: { to } }),
    remove: (path) => call("DELETE", entryUrl(path)),
    otp: (path) => call("GET", entryUrl(path, "otp")),
    uploadFile: (path, blob) => call("PUT", fileUrl(path), { raw: blob }),
    generate: ({ length = 24, symbols = true } = {}) =>
      call("POST", "/api/v1/generate", { json: { length, symbols } }),
    sync: () => call("POST", "/api/v1/sync"),
    importScan: (dir) => call("POST", "/api/v1/import/scan", { json: { dir } }),
    importChrome: (csv) => call("POST", "/api/v1/import/chrome", { json: { csv } }),
    importCommit: (session, items) => call("POST", "/api/v1/import/commit", { json: { session, items } }),
    importShred: (session, ids) => call("POST", "/api/v1/import/shred", { json: { session, ids } }),
    log: async (limit = 20) => (await call("GET", `/api/v1/log?limit=${limit}`)).commits,
  };
}

export async function connect(fetch) {
  const { csrf } = await createApi({ fetch, csrf: "" }).session();
  return createApi({ fetch, csrf });
}
