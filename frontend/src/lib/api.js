// Same-origin "/api/..." in production (Vercel routes /api to the FastAPI service);
// the Vite dev server proxies /api to the local backend (see vite.config.js).
import { recordError } from './errorLog';

export const API_BASE = import.meta.env.VITE_API_BASE ?? '';

const TOKEN_KEY = 'talentops.token';
let onUnauthorized = () => {};

export function getToken() {
  try { return localStorage.getItem(TOKEN_KEY) || ''; } catch { return ''; }
}
export function setToken(token) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token); else localStorage.removeItem(TOKEN_KEY);
  } catch { /* storage unavailable */ }
}
export function setUnauthorizedHandler(fn) { onUnauthorized = fn; }

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

/** JSON fetch with the staff token attached. Throws ApiError with the server's message. */
export async function api(path, { method = 'GET', body, headers = {}, raw = false } = {}) {
  const token = getToken();
  let res;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      headers: {
        ...(body !== undefined && !(body instanceof Blob) ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...headers,
      },
      body: body === undefined ? undefined : (body instanceof Blob ? body : JSON.stringify(body)),
    });
  } catch (err) {
    recordError(`${method} ${path.split('?')[0]} did not reach the server (${err.message})`, 'network');
    throw err;
  }
  if (res.status >= 500) recordError(`${method} ${path.split('?')[0]} failed with ${res.status}`, 'server');
  if (raw) return res;
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (res.status === 401 && token) onUnauthorized();
  if (!res.ok) {
    const detail = data?.detail;
    const message = typeof detail === 'string' ? detail
      : Array.isArray(detail) ? detail.map(d => d.msg).join(', ')
      : detail?.message || `Request failed (${res.status})`;
    throw new ApiError(message, res.status);
  }
  return data;
}
