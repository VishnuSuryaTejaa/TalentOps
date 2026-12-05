import React from 'react';
import { CheckCircle2, CircleDot, CircleDashed, CircleHelp, FlaskConical, Fingerprint, ShieldCheck, ScanText } from 'lucide-react';

/* The final hidden grading of the coding stages (app/workspace/grading.py): what the hidden tests say
   about the candidate's final code, ticket by ticket and for the feature, how strong their own tests are
   (run against bugs seeded into the reference solution), and new lint warnings. Facts only: the ratings they lead to are
   computed by documented rules (app/services/scoring.py). Staff only, never the candidate.
   `dark` for the full-screen workspace. */

const STATE = {
  fixed: ['Fixed', CheckCircle2],
  partly: ['Partly fixed', CircleDot],
  not_fixed: ['Not fixed', CircleDashed],
  unknown: ["Couldn't be tested", CircleHelp],
};
const FEATURE_STATE = { accepted: ['Accepted', CheckCircle2, 'fixed'], partly: ['Partly built', CircleDot, 'partly'],
  not_built: ['Not built', CircleDashed, 'not_fixed'], unknown: ["Couldn't be tested", CircleHelp, 'unknown'] };

const THEME = {
  light: {
    fixed: 'text-emerald-700', partly: 'text-amber-700', not_fixed: 'text-slate-500', unknown: 'text-slate-500',
    title: 'text-slate-900', meta: 'text-slate-500', body: 'text-slate-600', bad: 'text-rose-700',
    warn: 'border-amber-200 bg-amber-50 text-amber-900', pre: 'bg-slate-950 text-slate-200', mark: 'text-brand-500',
  },
  dark: {
    fixed: 'text-emerald-300', partly: 'text-amber-300', not_fixed: 'text-cream/45', unknown: 'text-cream/45',
    title: 'text-cream', meta: 'text-cream/45', body: 'text-cream/70', bad: 'text-rose-300',
    warn: 'border-amber-300/30 bg-amber-300/[0.07] text-amber-100', pre: 'bg-black/40 text-cream/75', mark: 'text-brand-300',
  },
};

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const times = (n) => (n === 1 ? 'once' : n === 2 ? 'twice' : `${n} times`);
// How many of their own tests pass on the final code, in words.
const passing = ({ total = 0, passed = 0 }) => (total === 1 ? (passed ? 'it passes' : 'it fails')
  : total === 2 && passed === 2 ? 'both pass' : passed === total ? 'all pass' : passed ? `${passed} pass` : 'none passes');
const when = (iso) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
};

function ticketMeta(t) {
  const parts = [`Bug: ${t.title}`, `difficulty ${t.difficulty}`];
  if (t.tests_passed != null) parts.push(`${t.tests_passed} of ${t.tests_total} hidden tests pass`);
  if (t.submitted) parts.push('submitted');
  else if (t.status === 'not_reached') parts.push('not reached');
  if (t.minutes != null) parts.push(`${t.minutes} min`);
  return parts.join(' · ');
}

function featureMeta(f) {
  const parts = [`Feature · difficulty ${f.difficulty}`];
  if (f.tests_passed != null) parts.push(`${f.tests_passed} of ${f.tests_total} acceptance tests pass`);
  if (f.submitted) parts.push('accepted when submitted');
  else if (f.status === 'not_reached') parts.push('not reached');
  else if (f.submissions) parts.push(`submitted ${times(f.submissions)}, not accepted`);
  if (f.minutes != null) parts.push(`${f.minutes} min`);
  return parts.join(' · ');
}

// Their own tests against the reference solution with bugs seeded into it: how many they catch.
function Strength({ s, c }) {
  if (!s) return null;
  const pct = s.score != null ? Math.round(s.score * 100) : null;
  return (
    <div className={`text-[12.5px] ${c.body}`}>
      <p className="flex items-start gap-1.5">
        <ShieldCheck size={13} className={`mt-px shrink-0 ${c.mark}`} aria-hidden />
        <span>Strength of their tests: {!s.checked || s.score == null
          ? <span className={c.meta}>{s.reason || 'not measured'}</span>
          : <><span className={`font-medium ${c.title}`}>caught {s.caught} of {plural(s.seeded, 'seeded bug')}</span> ({pct}%)
            {s.invalid ? ` · ${plural(s.invalid, 'test')} of theirs fail${s.invalid === 1 ? 's' : ''} on the reference solution and ${s.invalid === 1 ? "doesn't" : "don't"} count` : ''}</>}
        </span>
      </p>
      {s.bugs?.length > 0 && (
        <ul className="mt-1 ml-[19px] space-y-0.5">
          {s.bugs.map(b => (
            <li key={`${b.kind}-${b.id}`} className="flex gap-1.5">
              <span className={b.caught ? c.fixed : c.meta}>{b.caught ? 'caught' : 'missed'}</span>
              <span className="min-w-0">{b.kind === 'bug' ? `Ticket ${b.ticket} bug: ` : 'Feature mutant: '}{b.title}
                {b.caught && b.by?.length ? <span className={`font-mono text-[11px] ${c.meta}`}> · by {b.by.join(', ')}</span> : ''}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Lint({ lint, c }) {
  if (lint?.unsupported) {                       // a language with no linter yet, such as JavaScript
    return (
      <p className={`flex items-start gap-1.5 text-[12.5px] ${c.body}`}>
        <ScanText size={13} className={`mt-px shrink-0 ${c.mark}`} aria-hidden />
        <span>Lint: not measured. {lint.reason}</span>
      </p>
    );
  }
  if (!lint?.checked || !lint.files) return null;
  return (
    <div className={`text-[12.5px] ${c.body}`}>
      <p className="flex items-start gap-1.5">
        <ScanText size={13} className={`mt-px shrink-0 ${c.mark}`} aria-hidden />
        <span>Lint (pyflakes) on the {plural(lint.files, 'Python file')} they changed: {lint.count
          ? <span className={c.bad}>{plural(lint.count, 'new warning')}</span> : 'no new warnings'}</span>
      </p>
      {lint.count > 0 && (
        <ul className="mt-1 ml-[19px] space-y-0.5 font-mono text-[11px]">
          {lint.new.map((w, i) => <li key={i}>{w.path}: {w.message}</li>)}
          {lint.count > lint.new.length && <li>…</li>}
        </ul>
      )}
    </div>
  );
}

export default function GradingSummary({ grading: g, dark = false, changed }) {
  const c = THEME[dark ? 'dark' : 'light'];
  if (!g) return null;
  if (g.status !== 'graded') {
    return <p className={`text-[13px] ${c.body}`}>{g.status === 'error' ? 'Grading failed: ' : 'Not graded: '}{g.reason}</p>;
  }
  const own = g.own_tests || {};
  const broke = g.regression_count || 0;
  const doesnt = !g.started ? "doesn't start" : g.timed_out ? 'makes the tests time out' : 'gives no test results';
  return (
    <div className="space-y-3 text-left">
      <p className={`flex items-center gap-1.5 text-[12.5px] ${c.body}`}>
        <FlaskConical size={13} className={`shrink-0 ${c.mark}`} aria-hidden />
        <span>Hidden tests on the final code: {g.ran ? <>
          <span className={`font-medium ${c.title}`}>{g.suite.passed} of {g.suite.total}</span> official tests pass ·{' '}
          {broke ? <span className={c.bad}>broke {plural(broke, 'test')} that passed before</span> : 'nothing that worked was broken'}
        </> : <span className={c.bad}>not run, the final code {doesnt}</span>}</span>
      </p>
      {!g.ran && (
        <div className={`rounded-[10px] border px-3 py-2 text-[12.5px] ${c.warn}`}>
          Only the fixes verified when they were submitted count. The candidate may have been mid-edit when time ran out:
          watch the end of the replay.
          {g.output && (
            <details className="mt-1.5">
              <summary className="cursor-pointer select-none">Test output</summary>
              <pre className={`mt-1.5 max-h-48 overflow-auto rounded-md p-2 font-mono text-[11px] leading-snug whitespace-pre-wrap ${c.pre}`}>{g.output}</pre>
            </details>
          )}
        </div>
      )}
      <ol className="space-y-2">
        {(g.tickets || []).map(t => {
          const [label, Icon] = STATE[t.state] || STATE.unknown;
          return (
            <li key={t.n} className="flex items-start gap-3 text-[13px]">
              <Icon size={15} className={`mt-0.5 shrink-0 ${c[t.state] || c.unknown}`} aria-hidden />
              <span className="min-w-0 flex-1">
                <span className={c.title}>{t.ticket_title}</span>
                <span className={`block text-[12px] ${c.meta}`}><span className={`font-medium ${c[t.state] || c.unknown}`}>{label}</span> · {ticketMeta(t)}</span>
              </span>
            </li>
          );
        })}
        {g.feature && (() => {
          const f = g.feature;
          const [label, Icon, tone] = FEATURE_STATE[f.state] || FEATURE_STATE.unknown;
          return (
            <li key="feature" className="flex items-start gap-3 text-[13px]">
              <Icon size={15} className={`mt-0.5 shrink-0 ${c[tone]}`} aria-hidden />
              <span className="min-w-0 flex-1">
                <span className={c.title}>{f.ticket_title || f.title}</span>
                <span className={`block text-[12px] ${c.meta}`}><span className={`font-medium ${c[tone]}`}>{label}</span> · {featureMeta(f)}</span>
                {f.plan
                  ? <span className={`block mt-1 text-[12px] whitespace-pre-line ${c.body}`}>Plan{f.plans > 1 ? ` (version ${f.plans})` : ''}: {f.plan}</span>
                  : f.status !== 'not_reached' && <span className={`block mt-1 text-[12px] ${c.meta}`}>No plan written.</span>}
              </span>
            </li>
          );
        })()}
      </ol>
      {broke > 0 && (
        <p className={`text-[12.5px] ${c.bad}`}>Broken by their changes: <span className="font-mono text-[11.5px]">{g.regressions.join(', ')}</span>{broke > g.regressions.length ? ' …' : ''}</p>
      )}
      <p className={`text-[12.5px] ${c.body}`}>
        {own.files?.length
          ? (own.total ? <>Their tests: {plural(own.total, 'test')} in {own.files.join(', ')} · {passing(own)} ·{' '}
            <span title={(own.reproducing || []).join('\n') || undefined}>{own.reproducing?.length
              ? `${own.total === 1 ? 'it' : own.reproducing.length} ${own.reproducing.length === 1 ? 'reproduces' : 'reproduce'} a bug (fails on the starting code, passes after the fix)`
              : own.checked === false ? "couldn't check whether they reproduce a bug"
              : own.total === 1 ? "it doesn't reproduce a bug" : 'none reproduces a bug'}</span></>
            : `Their tests in ${own.files.join(', ')} didn't run`)
          : 'Wrote no tests of their own'}
        {` · ${g.test_runs ? `ran the tests ${times(g.test_runs)}` : 'never ran the tests'} · submitted ${plural(g.submissions || 0, 'fix', 'fixes')}`}
        {changed?.length ? ` · changed ${changed.join(', ')}` : ''}
      </p>
      <Strength s={g.test_strength} c={c} />
      <Lint lint={g.lint} c={c} />
      <p className={`flex items-start gap-1.5 text-[11.5px] ${c.meta}`}>
        <Fingerprint size={12} className="mt-px shrink-0" aria-hidden />
        <span>Graded {when(g.graded_at)} in a fresh sandbox from the stored final code <span className="font-mono">{g.files_hash}</span>; the same files always give this result.{g.task_changed ? ' The task has changed since the interview.' : ''}</span>
      </p>
    </div>
  );
}

/** The ratings the grading measures (Debugging, Testing), with the facts behind each. */
export function MeasuredRatings({ ratings, dark = false }) {
  const c = THEME[dark ? 'dark' : 'light'];
  if (!ratings?.length) return null;
  return (
    <div className="space-y-3 text-left">
      {ratings.map(r => (
        <div key={r.id}>
          <p className={`flex items-baseline gap-2 text-[13.5px] ${c.title}`}>
            <span className="font-medium">{r.name}</span>
            {r.must_have && <span className={`font-mono text-[9.5px] uppercase tracking-[0.1em] ${c.mark}`}>Must-have</span>}
            <span className="ml-auto tabular-nums font-semibold">{r.rating == null ? '—' : r.rating}<span className={`font-normal ${c.meta}`}>/4</span></span>
          </p>
          <ul className={`mt-1 space-y-0.5 text-[12.5px] ${c.body}`}>
            {(r.facts || []).map(f => <li key={f} className="flex gap-1.5"><span className={c.meta}>·</span>{f}</li>)}
          </ul>
          {r.confidence === 'low' && r.caveat && <p className={`mt-1 text-[12px] ${c.bad}`}>Uncertain: {r.caveat}.</p>}
        </div>
      ))}
    </div>
  );
}
