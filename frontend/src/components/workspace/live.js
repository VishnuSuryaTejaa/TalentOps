import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../../lib/api';
import { step } from './replay';

/* The observer's live mirror of the coding stage (build item 16).

   The monitor polls GET /api/rooms/:id/live every 2 seconds while the candidate codes. The first
   response brings the files they started from and every event document so far; each later one, asked
   with the last response's cursor, brings only the documents written since (a few again: the server
   overlaps a little for writes still in flight). Documents are kept by id and put in order as
   app/workspace/events.py's timeline() does, and the files are rebuilt with the replay's steps
   (replay.js). A batch missing from the middle of a browser stream for a few polls (written too late
   for the overlap) makes the next poll fetch everything again, once for that batch. */

const POLL_MS = 2000;
const AFTER_MS = 4000;          // after the stage ends, once more: the candidate's last batch
const GAP_POLLS = 3;
const FILE_EVENTS = new Set(['edit', 'reload', 'create', 'delete']);

/** Every event in order on the server's clock: one clock offset per browser stream (its smallest: the
    least network delay), and each stream's own order kept where clock estimates would swap two events. */
export function order(docs) {
  const offsets = new Map();
  for (const d of docs) if (!d.server) offsets.set(d.client_id, Math.min(offsets.get(d.client_id) ?? d.offset_ms, d.offset_ms));
  const out = [];
  for (const d of docs) {
    if (d.server) { for (const e of d.events) out.push({ ...e, src: 'server' }); continue; }
    const off = offsets.get(d.client_id);
    d.events.forEach((e, i) => out.push({ ...e, at_ms: e.t + off, src: 'client', stream: d.client_id, seq: d.seq, i }));
  }
  out.sort((a, b) => a.at_ms - b.at_ms);
  const slots = new Map();
  out.forEach((e, k) => {
    if (e.src !== 'client') return;
    if (!slots.has(e.stream)) slots.set(e.stream, []);
    slots.get(e.stream).push(k);
  });
  for (const positions of slots.values()) {
    const inOrder = positions.map(k => out[k]).sort((a, b) => a.seq - b.seq || a.i - b.i);
    positions.forEach((k, j) => { out[k] = inOrder[j]; });
  }
  return out;
}

/** Batches missing from the middle of a browser stream ("stream:seq"). */
export function gaps(docs) {
  const seen = new Map();
  for (const d of docs) {
    if (d.server) continue;
    if (!seen.has(d.client_id)) seen.set(d.client_id, new Set());
    seen.get(d.client_id).add(d.seq);
  }
  const out = [];
  for (const [stream, seqs] of seen) {
    const top = Math.max(...seqs);
    for (let n = 1; n < top; n += 1) if (!seqs.has(n)) out.push(`${stream}:${n}`);
  }
  return out;
}

/** What the mirror shows, from the starting files and every document so far. */
export function rebuild(start, docs) {
  const events = order(docs);
  const anchor = !events.some(e => e.src === 'client' && FILE_EVENTS.has(e.type));
  const at = {};                 // per file, where its latest change was (an offset): shown on opening it
  let files = start, active = null, lastRun = null, lastEdit = null, hidden = null, blurred = null;
  for (const e of events) {
    files = step(files, e, start, anchor);
    if (e.type === 'focus') {
      if (e.state === 'hidden') hidden ??= e.at_ms;
      else if (e.state === 'visible') hidden = null;
      else if (e.state === 'blur') blurred ??= e.at_ms;
      else blurred = null;
      continue;
    }
    if (e.src === 'client') { hidden = null; blurred = null; }      // typing or opening a file: they're back
    if (e.type === 'edit') { at[e.path] = Math.min(...e.changes.map(c => c.o)); lastEdit = e.at_ms; }
    else if (e.type === 'open') active = e.path;
    else if (e.type === 'tests' || e.type === 'submit') lastRun = e;
  }
  return {
    events, files, active, lastRun, lastEdit, at, gaps: gaps(docs),
    away: hidden != null ? { since: hidden, what: 'tab' } : blurred != null ? { since: blurred, what: 'window' } : null,
    changed: Object.keys({ ...start, ...files }).filter(p => start[p] !== files[p]).sort(),
  };
}

/** The mirror after one response: documents kept by id (a batch sent again replaces itself), and the
    files rebuilt only when a document is new or was written again. */
export function absorb(prev, res, receivedAt = Date.now()) {
  const fresh = Boolean(res.full) || !prev;
  const docs = new Map(fresh ? undefined : prev.docs);
  let moved = fresh;
  for (const d of res.docs || []) {
    const had = docs.get(d.id);
    if (!had || had.received_at !== d.received_at) { docs.set(d.id, d); moved = true; }
  }
  const talks = new Map(fresh ? undefined : prev.talks);
  let talked = fresh;
  for (const x of res.exchanges || []) {
    const had = talks.get(x.id);
    if (!had || JSON.stringify(had) !== JSON.stringify(x)) { talks.set(x.id, x); talked = true; }
  }
  const start = fresh ? res.start || {} : prev.start;
  return {
    ...(fresh ? {} : prev),
    start, docs, talks,
    cursor: res.cursor, skew: Date.parse(res.cursor) - receivedAt, polledAt: receivedAt,
    truncated: Boolean(res.truncated) || (!fresh && prev.truncated),
    ...(talked ? { exchanges: [...talks.values()].sort((a, b) => (a.n || 0) - (b.n || 0)) } : {}),
    ...(moved ? rebuild(start, [...docs.values()]) : {}),
  };
}

/** The one stretch where two texts differ: [from, to) of the old text, replaced by `text`. */
export function changeBetween(old, next) {
  const max = Math.min(old.length, next.length);
  let a = 0;
  while (a < max && old.charCodeAt(a) === next.charCodeAt(a)) a += 1;
  let b = 0;
  while (b < max - a && old.charCodeAt(old.length - 1 - b) === next.charCodeAt(next.length - 1 - b)) b += 1;
  return { from: a, to: old.length - b, text: next.slice(a, next.length - b) };
}

/** The mirror of one room's coding stage. `on`: the observer is looking at it; `live`: the stage is
    running (poll every 2 seconds, while the page is visible). When it stops: once now, once a little later. */
export function useLiveWorkspace(roomId, { on, live }) {
  const [mirror, setMirror] = useState(null);
  const [error, setError] = useState(null);
  const box = useRef({ mirror: null, busy: false, waiting: 0, healed: new Set() });

  const poll = useCallback(async () => {
    const b = box.current;
    if (b.busy) return;
    b.busy = true;
    try {
      const since = b.mirror?.cursor;
      const res = await api(`/api/rooms/${roomId}/live${since ? `?since=${encodeURIComponent(since)}` : ''}`);
      const next = absorb(b.mirror, res);
      const missing = (next.gaps || []).filter(g => !b.healed.has(g));
      b.waiting = missing.length ? b.waiting + 1 : 0;
      b.mirror = next;
      if (b.waiting >= GAP_POLLS) {          // still missing: fetch everything again, once for these
        missing.forEach(g => b.healed.add(g));
        b.waiting = 0;
        b.mirror = { ...next, cursor: null };
      }
      setMirror(next);
      setError(null);
    } catch (err) {
      setError(err);
    } finally {
      b.busy = false;
    }
  }, [roomId]);

  useEffect(() => {
    if (!on) return undefined;
    poll();
    if (!live) {
      const once = setTimeout(poll, AFTER_MS);
      return () => clearTimeout(once);
    }
    const every = setInterval(() => { if (document.visibilityState === 'visible') poll(); }, POLL_MS);
    return () => clearInterval(every);
  }, [on, live, poll]);

  return { mirror, error };
}
