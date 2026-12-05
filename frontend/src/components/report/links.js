/* Links from the report to the evidence behind each claim (docs/INTERVIEW_V2_PLAN.md, C14): an answer in
   the transcript, or a moment in the coding stage's replay.

   An answer's evidence id is T<turn>:<start>-<end>, a span of that answer's text. A replay moment is a
   time on the replay's clock (milliseconds on the server's clock), or a file and line of the final code,
   or an exchange with the AI assistant (A1, A2, …). */

/** {turn, start, end} of an evidence id, or null. */
export function parseEvidence(id = '') {
  const m = String(id).match(/^T(\d+):(\d+)-(\d+)$/);
  return m ? { turn: Number(m[1]), start: Number(m[2]), end: Number(m[3]) } : null;
}

const toMs = (iso) => {
  const t = iso ? new Date(iso).getTime() : NaN;
  return Number.isFinite(t) ? t : null;
};

/** The replay page opened at a moment: ?at=<ms>&file=<path>&line=<n>&ref=<A1>&diff=1 */
export function replayHref(base, { at, file, line, ref, diff } = {}) {
  const q = new URLSearchParams();
  if (at != null) q.set('at', String(Math.round(at)));
  if (file) q.set('file', file);
  if (line) q.set('line', String(line));
  if (ref) q.set('ref', ref);
  if (diff) q.set('diff', '1');
  const s = q.toString();
  return s ? `${base}?${s}` : base;
}

/** The moment a replay link asks for (the inverse of replayHref). */
export function readFocus(search) {
  const q = new URLSearchParams(search || '');
  const num = (k) => {
    const v = Number(q.get(k));
    return q.has(k) && Number.isFinite(v) && v > 0 ? v : null;
  };
  const focus = { at: num('at'), file: q.get('file') || null, line: num('line'), ref: q.get('ref') || null, diff: q.get('diff') === '1' };
  return focus.at != null || focus.file || focus.ref ? focus : null;
}

/** Where a fact of the work record happened, for the facts the Defend questions cite: a change in the
    final code (D1…), an exchange with the assistant (A1…), the test files they added (R2), or a time. */
export function factMoment(fact) {
  if (!fact) return null;
  if (fact.kind === 'diff') return fact.path ? { file: fact.path, line: fact.line, diff: true } : null;
  if (fact.kind === 'assistant') return /^A\d+$/.test(fact.id) ? { ref: fact.id, at: toMs(fact.at) } : null;
  if (fact.id === 'R2') return fact.path ? { file: fact.path } : null;
  const at = toMs(fact.at);
  return at != null ? { at } : null;
}

/** "m:ss" from the start of the coding stage. */
export function clock(value) {
  const s = Math.max(0, Math.floor((value || 0) / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** Minutes between two ISO times, or null. */
export function minutesBetween(a, b) {
  const x = toMs(a), y = toMs(b);
  return x != null && y != null && y >= x ? Math.round((y - x) / 6000) / 10 : null;
}

const times = (n) => (n === 1 ? 'once' : n === 2 ? 'twice' : `${n} times`);

/** The replay moments behind a coding competency's rating, from how they worked
    (app/workspace/analytics.py): [{label, moment}]. */
export function codingMoments(competencyId, worked) {
  if (!worked) return [];
  const id = String(competencyId || '').replace(/^task\./, '');
  const out = [];
  if (id === 'debugging') {
    for (const t of worked.tickets || []) {
      if (t.status === 'not_reached') continue;
      if (t.fixed_ms) out.push({ label: `Ticket ${t.n} fixed`, moment: { at: t.fixed_ms } });
      else if (t.opened_ms) out.push({ label: `Ticket ${t.n} opened`, moment: { at: t.opened_ms } });
    }
    const runs = worked.runs || [];
    const broke = runs.find(r => r.kind === 'submit' && r.feature == null && r.regressions);
    if (broke) out.push({ label: `A submission broke ${broke.regressions === 1 ? 'a test' : `${broke.regressions} tests`}`, moment: { at: broke.at_ms } });
  } else if (id === 'testing') {
    const t = worked.testing || {};
    if (t.first_run_ms) out.push({ label: 'First test run', moment: { at: t.first_run_ms } });
    if (t.reproduced?.failed_ms) out.push({ label: 'Their test fails', moment: { at: t.reproduced.failed_ms } });
    if (t.reproduced?.passed_ms) out.push({ label: 'Their test passes', moment: { at: t.reproduced.passed_ms } });
    const f = t.final_tested;
    if (f?.at_ms) out.push({ label: f.tested ? (f.by === 'submit' ? 'Submitted the final code' : 'Tested the final code') : 'Last run', moment: { at: f.at_ms } });
  } else if (id === 'building') {
    const f = worked.feature;
    if (f?.opened_ms) out.push({ label: 'The feature opened', moment: { at: f.opened_ms } });
    if (f?.first_plan_ms) out.push({ label: 'Wrote a plan', moment: { at: f.first_plan_ms } });
    if (f?.accepted_ms) out.push({ label: 'The feature accepted', moment: { at: f.accepted_ms } });
    else {
      const last = (worked.runs || []).filter(r => r.kind === 'submit' && r.feature != null).pop();
      if (last) out.push({ label: 'Last feature submission', moment: { at: last.at_ms } });
    }
  } else if (id === 'ai_judgment') {
    const a = worked.assistant || {};
    for (const ex of (a.exchanges || []).slice(0, 4)) out.push({ label: ex.ref, moment: { ref: ex.ref, at: ex.at_ms } });
    for (const p of (a.applied_changes || []).slice(0, 3)) out.push({ label: `Applied ${p.ref}`, moment: { at: p.at_ms, file: p.path, line: p.lines?.[0] } });
  }
  return out;
}

/** "Ran the tests twice", for the summary line of the runs table. */
export function runsSummary(testing) {
  if (!testing) return '';
  const parts = [testing.runs ? `Ran the tests ${times(testing.runs)}` : 'Never ran the tests'];
  if (testing.submits) parts.push(`submitted ${testing.submits} fix${testing.submits === 1 ? '' : 'es'}`);
  if (testing.feature_submits) parts.push(`submitted the feature ${times(testing.feature_submits)}`);
  return parts.join(' · ');
}
