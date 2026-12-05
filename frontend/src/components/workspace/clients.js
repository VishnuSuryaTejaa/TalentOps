import { api, API_BASE, getToken } from '../../lib/api';

/** Event batches; the last one, sent as the page goes away, uses a request the browser finishes on its own. */
function postEvents(url, headers, batch, closing) {
  if (!closing) return api(url, { method: 'POST', headers, body: batch });
  const token = getToken();
  return fetch(`${API_BASE}${url}`, {
    method: 'POST', keepalive: true, body: JSON.stringify(batch),
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}), ...headers },
  });
}

/** The calls WorkspaceView needs, against one of the two homes a workspace can have. */
function clientFor(base, headers = {}) {
  const q = (path) => `?path=${encodeURIComponent(path)}`;
  return {
    view: () => api(base, { headers }),
    files: () => api(`${base}/files`, { headers }),
    read: (path) => api(`${base}/file${q(path)}`, { headers }),
    save: (path, content, base_hash) => api(`${base}/file`, { method: 'PUT', headers, body: { path, content, base_hash: base_hash || null } }),
    remove: (path) => api(`${base}/file${q(path)}`, { method: 'DELETE', headers }),
    tests: () => api(`${base}/tests`, { method: 'POST', headers }),
    submit: () => api(`${base}/submit`, { method: 'POST', headers }),
    done: () => api(`${base}/done`, { method: 'POST', headers }),
    // The Build stage: the candidate's plan for the feature (every version is kept).
    plan: (text) => api(`${base}/plan`, { method: 'POST', headers, body: { text } }),
    events: (batch, closing) => postEvents(`${base}/events`, headers, batch, closing),
    // The restricted AI assistant (app/workspace/assistant.py).
    assistant: () => api(`${base}/assistant`, { headers }),
    ask: (body) => api(`${base}/assistant`, { method: 'POST', headers, body }),
    hypothesis: (text) => api(`${base}/assistant/hypothesis`, { method: 'POST', headers, body: { text } }),
    decide: (ref, index, action, lines = null) => api(`${base}/assistant/patch`, {
      method: 'POST', headers, body: { ref, index, action, start_line: lines?.[0] ?? null, end_line: lines?.[1] ?? null },
    }),
  };
}

/** A candidate in an interview: the workspace token handed out when the coding stage opened. */
export const interviewClient = (roomId, token) => clientFor(`/api/rooms/${roomId}/workspace`, { 'X-Workspace-Token': token });

/** A staff member's practice run (their own login). */
export const practiceClient = (pid) => clientFor(`/api/practice/${pid}`);

/** Reviewers: an interview's coding stage, to replay. */
export const interviewReplay = (roomId) => api(`/api/rooms/${roomId}/replay`);

/** A staff member's own practice run, to replay. */
export const practiceReplay = (pid) => api(`/api/practice/${pid}/replay`);

/** The interview page's integrity events (app/rooms/integrity.py): leaving the page or the window, a
    second screen, full screen in the coding stage. */
export const integrityEvents = (roomId) => (batch, closing) => postEvents(`/api/rooms/${roomId}/integrity/events`, {}, batch, closing);

/** Reviewers: an interview's integrity flags, and a decision on one ("cleared", "confirmed" or "open"). */
export const integrityReport = (roomId) => api(`/api/rooms/${roomId}/integrity`);
export const integrityDecision = (roomId, flagId, decision, note = '') =>
  api(`/api/rooms/${roomId}/integrity/${encodeURIComponent(flagId)}`, { method: 'POST', body: { decision, note } });
