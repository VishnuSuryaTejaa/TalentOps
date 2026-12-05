/* Rebuild any moment of a coding session from its starting files and event log
   (app/workspace/events.py has the same logic, used to prove the replay is faithful). Editor offsets
   are UTF-16 code units, which is what JavaScript strings use. */

import { lineSpan } from './assistantFacts';

const FILE_EVENTS = new Set(['edit', 'reload', 'create', 'delete']);
const CHECKPOINT_EVERY = 100;

export function applyChanges(text, changes) {
  let out = text;
  for (const c of [...changes].sort((a, b) => b.o - a.o)) out = out.slice(0, c.o) + c.x + out.slice(c.o + c.l);
  return out;
}

export function step(files, e, start, anchor) {
  if (e.type === 'edit') return { ...files, [e.path]: applyChanges(files[e.path] ?? '', e.changes) };
  if (e.type === 'reload') return { ...files, [e.path]: e.content };
  if (e.type === 'create') return files[e.path] === undefined ? { ...files, [e.path]: '' } : files;
  if (e.type === 'delete') { const next = { ...files }; delete next[e.path]; return next; }
  // With no editor events at all (e.g. code changed through the API), the code snapshot taken at each
  // test run or submission is the best record of the files.
  if (anchor && (e.type === 'tests' || e.type === 'submit') && e.files) {
    const next = { ...start, ...e.files };
    for (const p of e.deleted || []) delete next[p];
    return next;
  }
  return files;
}

const ms = (iso) => (iso ? new Date(iso).getTime() : null);

/** Time into the stage, as m:ss. */
export function clock(msValue) {
  const sec = Math.max(0, Math.floor(msValue / 1000));
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`;
}
const clip = (text, n) => { const t = String(text || '').replace(/\s+/g, ' ').trim(); return t.length > n ? `${t.slice(0, n - 1)}…` : t; };
export const featureVerdict = (e) => e.accepted ? 'accepted'
  : e.started === false ? 'the service didn’t start'
  : e.checks === e.of && e.regressions ? `every check passes, but ${e.regressions} other test${e.regressions === 1 ? '' : 's'} broke`
  : `${e.checks} of ${e.of} checks pass`;
// Why a coding stage ended, as the stage strip says it ("required_done" in Build: the feature was accepted).
const STAGE_END = { time_up: 'time ran out', candidate_done: 'they finished early', required_done: 'its work was done', not_available: 'not available' };
const stageEnd = (reason, feature) => (feature && reason === 'required_done' ? 'the feature was accepted'
  : STAGE_END[reason] || String(reason || '').replace(/_/g, ' '));

export function prepare(data) {
  const events = data.events || [];
  const start = data.start || {};
  const anchor = !events.some(e => e.src === 'client' && FILE_EVENTS.has(e.type));
  const checkpoints = [{ i: -1, files: start }];
  let files = start;
  let changes = 0;
  events.forEach((e, i) => {
    const next = step(files, e, start, anchor);
    if (next !== files) {
      files = next;
      changes += 1;
      if (changes % CHECKPOINT_EVERY === 0) checkpoints.push({ i, files });
    }
  });
  const times = events.map(e => e.at_ms);
  const began = ms(data.stage?.started_at) ?? times[0] ?? Date.now();
  const ended = Math.max(ms(data.stage?.ended_at) ?? 0, times[times.length - 1] ?? 0, began + 1000);
  return {
    events, start, anchor, checkpoints, times, t0: Math.min(began, times[0] ?? began), t1: ended,
    snapshots: anchor && events.some(e => (e.type === 'tests' || e.type === 'submit') && e.files),
    firstOpen: events.find(e => e.type === 'open')?.path ?? null,                  // what the candidate saw first
    changed: Object.keys({ ...start, ...files }).filter(p => start[p] !== files[p]).sort(),   // by the end
  };
}

function lastAtOrBefore(sorted, value) {
  let lo = 0, hi = sorted.length - 1, found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (sorted[mid] <= value) { found = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return found;
}

/** The files, the file the candidate had open, and the latest test run or submission at time t. */
export function stateAt(model, t) {
  const index = lastAtOrBefore(model.times, t);
  const cp = model.checkpoints[lastAtOrBefore(model.checkpoints.map(c => c.i), index)] || model.checkpoints[0];
  let files = cp.files;
  for (let i = cp.i + 1; i <= index; i++) files = step(files, model.events[i], model.start, model.anchor);
  let active = null, lastRun = null;
  for (let i = index; i >= 0 && (!active || !lastRun); i--) {
    const e = model.events[i];
    if (!active && e.type === 'open') active = e.path;
    if (!lastRun && (e.type === 'tests' || e.type === 'submit')) lastRun = e;
  }
  return { files, active, lastRun, index };
}

/** The moments worth marking on the timeline, in order. */
export function moments(model, stageLog = []) {
  const out = [];
  let hiddenAt = null;
  for (const e of model.events) {
    if (e.type === 'tests') out.push({ at: e.at_ms, tone: e.failed ? 'bad' : 'good', label: `Ran the tests: ${e.passed} of ${e.total} passed` });
    else if (e.type === 'submit' && e.feature != null) out.push({ at: e.at_ms, tone: e.accepted ? 'good' : 'warn', label: `Submitted the feature: ${featureVerdict(e)}` });
    else if (e.type === 'submit') out.push({ at: e.at_ms, tone: e.fixed ? 'good' : 'warn', label: `Submitted ticket ${e.ticket}: ${e.fixed ? 'fixed' : 'not fixed yet'}` });
    else if (e.type === 'plan') out.push({ at: e.at_ms, tone: 'info', label: `Wrote a plan for the feature: “${clip(e.text, 90)}”` });
    else if (e.type === 'paste') out.push({ at: e.at_ms, tone: 'warn', label: `Pasted ${e.lines} line${e.lines === 1 ? '' : 's'} (${e.chars} characters) into ${e.path}` });
    else if (e.type === 'create') out.push({ at: e.at_ms, tone: 'info', label: `Created ${e.path}` });
    else if (e.type === 'delete') out.push({ at: e.at_ms, tone: 'info', label: `Deleted ${e.path}` });
    else if (e.type === 'hypothesis') out.push({ at: e.at_ms, tone: 'ai', label: `Hypothesis for ticket ${e.ticket}: “${clip(e.text, 90)}”` });
    else if (e.type === 'assistant') {
      const offered = e.offered ? ` · suggested ${e.offered} change${e.offered === 1 ? '' : 's'}` : '';
      out.push({ at: e.at_ms, tone: 'ai', label: `Asked the assistant (${e.ref}): “${clip(e.message, 70)}”${e.withheld ? ' · held back until a hypothesis' : offered}` });
    } else if (e.type === 'assistant_patch') {
      const what = { applied: `Applied the assistant's change${e.lines ? ` to ${lineSpan(e.lines)}` : ''}`,
        dismissed: "Dismissed the assistant's change", stale: "The assistant's change no longer matched the file" }[e.action] || e.action;
      out.push({ at: e.at_ms, tone: e.action === 'applied' ? 'ai' : 'muted', label: `${what} (${e.ref})` });
    }
    else if (e.type === 'focus' && e.state === 'hidden') hiddenAt = e.at_ms;
    else if (e.type === 'focus' && e.state === 'visible' && hiddenAt != null) {
      out.push({ at: hiddenAt, tone: 'muted', label: `Left the tab for ${Math.max(1, Math.round((e.at_ms - hiddenAt) / 1000))}s` });
      hiddenAt = null;
    }
  }
  if (hiddenAt != null) out.push({ at: hiddenAt, tone: 'muted', label: 'Left the tab' });
  for (const entry of stageLog) {
    const n = (entry.item || '').match(/-(\d+)$/)?.[1];
    const at = ms(entry.at);
    const feature = String(entry.stage || '').startsWith('build');
    if (entry.event === 'item_unlocked') out.push({ at, tone: 'info', label: feature ? 'The feature opened' : `Ticket ${n} opened` });
    else if (entry.event === 'item_timed_out') out.push({ at, tone: 'warn', label: feature ? 'The feature: time ran out' : `Ticket ${n}: time box ended` });
    else if (entry.event === 'stage_ended') out.push({ at, tone: 'info', label: `${feature ? 'Build' : 'Coding'} stage ended (${stageEnd(entry.reason, feature)})` });
  }
  return out.filter(m => m.at != null).sort((a, b) => a.at - b.at);
}
