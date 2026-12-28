// API client: one place for fetch, auth handling, errors and task polling.

export class ApiError extends Error {
  /** @param {number} status @param {string} message @param {any} [data] */
  constructor(status, message, data) { super(message); this.status = status; this.data = data; }
}

let onUnauthorized = () => {};
let onLimit = () => {};
export function setUnauthorizedHandler(fn) { onUnauthorized = fn; }
/** Called when the server says a plan limit or locked feature blocked the request (HTTP 402). */
export function setLimitHandler(fn) { onLimit = fn; }

/**
 * @param {string} path
 * @param {{method?: string, body?: any, form?: FormData, signal?: AbortSignal}} [opts]
 */
const WAKING = "JobPilot is waking up (the free server sleeps when nobody is using it). Please wait a moment and try again.";
const RETRY_STATUS = new Set([0, 502, 503, 504]);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Reads are retried automatically (2 s, 5 s, 10 s) while the server is starting up or briefly unavailable,
 *  and once after a 429 using the server's Retry-After. Writes are never retried automatically. */
export async function api(path, opts = {}) {
  const method = opts.method || (opts.body !== undefined || opts.form ? "POST" : "GET");
  const delays = method === "GET" ? [2000, 5000, 10000] : [];
  let rateRetried = false;
  for (let attempt = 0; ; attempt++) {
    try {
      return await apiOnce(path, opts);
    } catch (e) {
      const maintenance = e.status === 503 && e.data && e.data.maintenance;
      if (method === "GET" && e.status === 429 && !rateRetried && !path.startsWith("/api/auth")) {
        rateRetried = true;
        await sleep(Math.min(15, Number(e.data?.retry_after) || 5) * 1000);
        continue;
      }
      if (RETRY_STATUS.has(e.status) && !maintenance && attempt < delays.length && e.name !== "AbortError") {
        await sleep(delays[attempt]);
        continue;
      }
      if (RETRY_STATUS.has(e.status) && !maintenance) e.message = navigator.onLine ? WAKING : "You appear to be offline.";
      throw e;
    }
  }
}

async function apiOnce(path, opts = {}) {
  const headers = { "X-Requested-With": "JobPilot", Accept: "application/json" };
  let body;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(opts.body); }
  let res;
  try {
    res = await fetch(path, { method: opts.method || (body ? "POST" : "GET"), headers, body, credentials: "same-origin", signal: opts.signal });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError(0, navigator.onLine ? WAKING : "You appear to be offline.");
  }
  if (res.status === 401 && !path.startsWith("/api/auth") && path !== "/api/session") { onUnauthorized(); throw new ApiError(401, "Please sign in"); }
  const ct = res.headers.get("content-type") || "";
  const data = ct.includes("application/json") ? await res.json().catch(() => null) : await res.text();
  if (!res.ok) {
    const det = data && data.detail;
    const msg = det ? (typeof det === "string" ? det : det.message || (Array.isArray(det) ? det.map((x) => x.msg).filter(Boolean).join("; ") : "") || "Request failed")
      : `Request failed (${res.status})`;
    if (res.status === 402) onLimit(data);
    throw new ApiError(res.status, msg, data);
  }
  return data;
}

export const get = (p, o) => api(p, o);
export const post = (p, body) => api(p, { method: "POST", body: body ?? {} });
export const put = (p, body) => api(p, { method: "PUT", body });
export const patch = (p, body) => api(p, { method: "PATCH", body });
export const del = (p) => api(p, { method: "DELETE" });

/** Upload with progress (XHR) */
export function upload(path, file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const form = new FormData(); form.append("file", file);
    xhr.open("POST", path); xhr.setRequestHeader("X-Requested-With", "JobPilot");
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress?.(e.loaded / e.total); };
    xhr.onload = () => {
      let data = null; try { data = JSON.parse(xhr.responseText); } catch { /* not json */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else { if (xhr.status === 401) onUnauthorized(); if (xhr.status === 402) onLimit(data); reject(new ApiError(xhr.status, data?.detail || `Upload failed (${xhr.status})`, data)); }
    };
    xhr.onerror = () => reject(new ApiError(0, "Network error during upload"));
    xhr.send(form);
  });
}

/**
 * Poll a background task until it finishes.
 * @param {string} id
 * @param {(t:any)=>void} [onUpdate]
 */
export async function waitTask(id, onUpdate, { interval = 2000, timeout = 15 * 60 * 1000 } = {}) {
  const start = Date.now();
  for (;;) {
    const t = await get(`/api/tasks/${id}`);
    onUpdate?.(t);
    if (!["queued", "running"].includes(t.status)) return t;
    if (Date.now() - start > timeout) throw new ApiError(408, "The task is taking longer than expected; check Activity & Logs.");
    await new Promise((r) => setTimeout(r, document.hidden ? interval * 3 : interval));   // poll gently; slower in a hidden tab
  }
}
