import React from 'react';
import { ClipboardPaste, FlaskConical, ListOrdered, Sparkles, Timer } from 'lucide-react';
import { ReplayLink } from './Evidence';
import { latestHypotheses } from '../workspace/assistantFacts';

/* How the candidate worked in the coding stages (app/workspace/analytics.py): every test run and
   submission, time per ticket and on the feature, how they tested, how they used the AI assistant,
   pastes and pauses.
   Facts from the log, not ratings; each links to its moment in the replay. */

const n = (count, one, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;
const times = (count) => (count === 1 ? 'once' : count === 2 ? 'twice' : `${count} times`);
const mins = (m) => (m == null ? '' : m < 1 ? `${Math.max(1, Math.round(m * 60))}s` : `${m % 1 ? m.toFixed(1) : m} min`);
const ITEM = { done: 'fixed', timed_out: 'its time box ran out', skipped: 'not finished when the stage ended', active: 'still open' };
const FEATURE_ITEM = { ...ITEM, done: 'accepted', timed_out: 'the time ran out' };

function Section({ icon: Icon, title, children }) {
  return (
    <div className="mt-4 border-t border-slate-900/[0.07] pt-3">
      <p className="text-[11px] font-semibold uppercase tracking-[0.08em] text-slate-500 flex items-center gap-1.5"><Icon size={12} className="text-brand-500" /> {title}</p>
      <div className="mt-1.5">{children}</div>
    </div>
  );
}

function Fact({ children }) {
  return <li className="flex gap-2 leading-relaxed"><span className="text-slate-400">·</span><span className="min-w-0">{children}</span></li>;
}

function runResult(r) {
  if (r.kind === 'tests') {
    return <>{r.timed_out ? 'Timed out' : `${r.passed} of ${r.total} passed`}{r.failing?.length ? <> · failing: <span className="font-mono text-[11.5px]">{r.failing.join(', ')}</span></> : null}</>;
  }
  if (r.feature != null) {
    if (r.accepted) return <span className="text-emerald-700">Accepted</span>;
    if (r.started === false) return <span className="text-rose-700">The service didn’t start with their change</span>;
    if (r.checks === r.of && r.regressions) return <span className="text-amber-700">Every check passed, but {n(r.regressions, 'other test')} broke</span>;
    return `${r.checks} of ${r.of} checks pass`;
  }
  if (r.fixed) return <span className="text-emerald-700">Fixed</span>;
  if (r.started === false) return <span className="text-rose-700">The service didn’t start with their change</span>;
  if (r.bug_fixed) return <span className="text-amber-700">The bug was fixed, but {n(r.regressions, 'other test')} broke</span>;
  return 'Not fixed yet';
}

/** Every test run and submission in order, with the tickets and the feature opening between them. */
function RunsTable({ worked, base }) {
  const f = worked.feature;
  const rows = [
    ...(worked.tickets || []).filter(t => t.opened_ms).map(t => ({ at: t.opened_ms, what: `Ticket ${t.n} opened`, result: t.title })),
    ...(f?.opened_ms ? [{ at: f.opened_ms, what: 'The feature opened', result: f.title }] : []),
    ...(f?.first_plan_ms ? [{ at: f.first_plan_ms, what: 'Wrote a plan', result: `${mins(f.first_plan_min) || 'right'} after the feature opened${f.plans > 1 ? `, revised ${times(f.plans - 1)} later` : ''}` }] : []),
    ...(worked.runs || []).map(r => ({ at: r.at_ms, what: r.kind === 'tests' ? 'Ran the tests' : r.feature != null ? 'Submitted the feature' : `Submitted ticket ${r.ticket}`, result: runResult(r) })),
  ].sort((a, b) => a.at - b.at);
  if (!(worked.runs || []).length) return <p className="text-[12.5px] text-slate-600">They never ran the tests or submitted anything.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[12.5px]">
        <thead>
          <tr className="text-left text-[10.5px] uppercase tracking-[0.08em] text-slate-400">
            <th className="font-medium pb-1 pr-3 w-[86px]">When</th><th className="font-medium pb-1 pr-3">What</th><th className="font-medium pb-1">Result</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((row, i) => (
            <tr key={i} className="align-top">
              <td className="py-1.5 pr-3"><ReplayLink base={base} moment={{ at: row.at }} t0={worked.began_ms} /></td>
              <td className="py-1.5 pr-3 text-slate-800 whitespace-nowrap">{row.what}</td>
              <td className="py-1.5 text-slate-600">{row.result}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ticketLine(t) {
  if (t.status === 'not_reached') return `Ticket ${t.n}: not reached`;
  const parts = [mins(t.minutes), t.test_runs ? n(t.test_runs, 'test run') : 'no test runs',
    t.submits ? n(t.submits, 'submission') : 'not submitted', ITEM[t.status] || t.status];
  return `Ticket ${t.n}: ${parts.filter(Boolean).join(', ')}`;
}

function featureLine(f) {
  if (f.status === 'not_reached') return 'The feature: not reached';
  const plan = f.plans ? `plan after ${mins(f.first_plan_min) || 'a moment'}${f.plans > 1 ? ` (${n(f.plans, 'version')})` : ''}` : 'no plan';
  const parts = [mins(f.minutes), plan, f.test_runs ? n(f.test_runs, 'test run') : 'no test runs',
    f.submits ? n(f.submits, 'submission') : 'not submitted', FEATURE_ITEM[f.status] || f.status];
  return `The feature: ${parts.filter(Boolean).join(', ')}`;
}

function Testing({ worked, base }) {
  const t = worked.testing || {};
  const at = (ms, label) => <ReplayLink base={base} moment={{ at: ms }} t0={worked.began_ms} label={label} />;
  const out = [];
  if (!t.runs) out.push(<Fact key="none">Never ran the tests.</Fact>);
  else if (t.before_changing === true) out.push(<Fact key="first">Ran the tests before changing anything {at(t.first_run_ms)}</Fact>);
  else if (t.before_changing === false) out.push(<Fact key="first">First ran the tests after they’d started changing the code {at(t.first_run_ms)}</Fact>);
  const r = t.reproduced;
  if (r) {
    const names = <span className="font-mono text-[11.5px]">{r.tests.join(', ')}</span>;
    out.push(r.passed_ms
      ? <Fact key="repro">Reproduced the bug with a test of their own first: {names} failed {at(r.failed_ms)} and passed after their change {at(r.passed_ms)}</Fact>
      : <Fact key="repro">Their test {names} failed {at(r.failed_ms)} and didn’t pass in a later run.</Fact>);
  }
  const f = t.final_tested;
  if (f?.tested) out.push(<Fact key="final">Their final code is exactly what they last {f.by === 'submit' ? 'submitted' : 'tested'} {at(f.at_ms)}</Fact>);
  else if (f && f.at_ms) out.push(<Fact key="final">Changed the code after their last run {at(f.at_ms, 'last run')}, so the final code wasn’t run before the end.</Fact>);
  else if (f) out.push(<Fact key="final">Never ran their final code.</Fact>);
  return <ul className="space-y-1 text-[12.5px] text-slate-700">{out}</ul>;
}

function Assistant({ worked, base, summary, rated }) {
  const a = worked.assistant || {};
  const at = (moment, label) => <ReplayLink base={base} moment={moment} t0={worked.began_ms} label={label} />;
  if (a.mode === 'off') return <p className="text-[12.5px] text-slate-600">No AI assistant in this exercise.</p>;
  const hyps = latestHypotheses(summary);
  const decided = [a.applied && `applied ${a.applied}`, a.dismissed && `dismissed ${a.dismissed}`,
    a.undecided && `didn’t decide on ${a.undecided}`, a.stale && `${a.stale} no longer matched their file`].filter(Boolean);
  return (
    <>
      <ul className="space-y-1 text-[12.5px] text-slate-700">
        <Fact>{a.mode === 'pair' ? 'Pair' : 'Explain'} mode · {a.asked ? <>asked it {times(a.asked)}{summary?.max_messages ? ` (of ${summary.max_messages} messages)` : ''}, first {at({ at: a.first_ask_ms })}</> : 'they didn’t use it'}</Fact>
        {a.asked > 0 && (
          <Fact>Exchanges: <span className="inline-flex flex-wrap gap-1 align-middle">{(a.exchanges || []).map(ex => (
            <span key={ex.ref} title={ex.message}>{at({ ref: ex.ref, at: ex.at_ms }, ex.ref)}</span>))}</span></Fact>
        )}
        {(a.hypotheses > 0 || a.held_back > 0) && (
          <Fact>Wrote {n(a.hypotheses, 'hypothesis', 'hypotheses')}{a.held_back ? `; ${a.held_back === 1 ? 'one answer was' : `${a.held_back} answers were`} held back until they did` : ''}.</Fact>
        )}
        {a.suggested > 0 && <Fact>It suggested {n(a.suggested, 'change')}: they {decided.join(', ') || 'didn’t act on them'}.</Fact>}
        {(a.applied_changes || []).map((p, i) => (
          <Fact key={`ap${i}`}>Applied {p.ref}’s change to {p.path}{p.lines ? `, line ${p.lines[0]}` : ''} {at({ at: p.at_ms, file: p.path, line: p.lines?.[0] })}
            {p.checked_ms ? <>, then {p.checked_by === 'submit' ? 'submitted' : 'ran the tests'} {at({ at: p.checked_ms })}</> : ', and never ran the tests after it'}</Fact>
        ))}
        {a.lines && a.lines.added > 0 && a.applied > 0 && (
          <Fact>{a.lines.from_assistant} of the {n(a.lines.added, 'line')} they added in their final code {a.lines.from_assistant === 1 ? 'matches' : 'match'} the assistant’s applied suggestions.</Fact>
        )}
      </ul>
      {hyps.length > 0 && (
        <ul className="mt-2 space-y-1 text-[12.5px] text-slate-700">
          {hyps.map(h => <li key={h.ticket}><span className="font-mono text-[11px] text-slate-400 mr-1.5">T{h.ticket}</span>“{h.text}”{h.revised ? <span className="text-slate-400"> (revised {h.revised === 1 ? 'once' : `${h.revised} times`})</span> : null}</li>)}
        </ul>
      )}
      <p className="mt-2 text-[11.5px] text-slate-400">
        {rated?.rating != null ? `Judgment with AI: ${Number(rated.rating).toFixed(Number.isInteger(Number(rated.rating)) ? 0 : 1)}/4, rated from their answers about it in Defend (see Competencies). ` : 'Judgment with AI isn’t rated in this interview. '}
        These are facts from the log, not a rating.
      </p>
    </>
  );
}

// Where pasted text came from (app/rooms/integrity.py inserts()); pastes from outside are integrity flags.
const SOURCES = { outside: 'from outside the workspace', assistant: 'from the assistant’s replies', workspace: 'from their own code or the tickets' };

function PastesAndPauses({ worked, base }) {
  const p = worked.pastes || {}, q = worked.pauses || {};
  const from = p.sources ? Object.entries(SOURCES).filter(([k]) => p.sources[k]).map(([k, text]) => `${p.sources[k]} ${text}`) : null;
  const at = (moment, label) => <ReplayLink base={base} moment={moment} t0={worked.began_ms} label={label} />;
  return (
    <ul className="space-y-1 text-[12.5px] text-slate-700">
      <Fact>{p.count ? <>Pasted into the editor {times(p.count)}, {n(p.chars, 'character')} in all; the largest, {n(p.largest.lines, 'line')} into {p.largest.path} {at({ at: p.largest.at_ms, file: p.largest.path })}.{' '}
        {from ? (from.length > 0 && <span className="text-slate-500">{from.join(', ')}.</span>) : <span className="text-slate-400">Copying within their own files counts too.</span>}</>
        : 'No pastes into the editor.'}</Fact>
      <Fact>{q.count ? <>{n(q.count, 'pause')} of {q.threshold_min}+ minutes with nothing recorded, {mins(q.minutes)} in all:{' '}
        <span className="inline-flex flex-wrap gap-1 align-middle">{q.gaps.map(g => (
          <span key={g.from_ms} title={g.hidden_min ? `The tab was hidden for ${mins(g.hidden_min)} of it` : undefined}>{at({ at: g.from_ms }, `${mins(g.minutes)}${g.hidden_min ? ', tab hidden' : ''}`)}</span>))}</span>
        {' '}<span className="text-slate-400">Reading code isn’t recorded, so a pause may be reading.</span></>
        : `No pauses of ${q.threshold_min || 2}+ minutes.`}</Fact>
    </ul>
  );
}

/** `worked`: how they worked (the replay summary's behavior); `base`: the replay page's path; `assistant`:
    the assistant's staff summary (budget, hypotheses); `rated`: the evaluation's "Judgment with AI" row,
    when Defend rated it. */
export default function HowTheyWorked({ worked, base, assistant, rated }) {
  return (
    <>
      <Section icon={ListOrdered} title="Test runs and submissions">
        <RunsTable worked={worked} base={base} />
      </Section>
      <Section icon={Timer} title={worked.feature ? 'Time per ticket and on the feature' : 'Time per ticket'}>
        <ul className="space-y-0.5 text-[12.5px] text-slate-700">
          {(worked.tickets || []).map(t => <Fact key={t.n}>{ticketLine(t)}</Fact>)}
          {worked.feature && <Fact key="feature">{featureLine(worked.feature)}</Fact>}
        </ul>
      </Section>
      <Section icon={FlaskConical} title="How they tested">
        <Testing worked={worked} base={base} />
      </Section>
      <Section icon={Sparkles} title="AI assistant">
        <Assistant worked={worked} base={base} summary={assistant} rated={rated} />
      </Section>
      <Section icon={ClipboardPaste} title="Pastes and pauses">
        <PastesAndPauses worked={worked} base={base} />
      </Section>
    </>
  );
}
