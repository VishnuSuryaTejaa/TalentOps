import React from 'react';
import { plannedBy, PROBE_KIND as KIND } from './defendPlan';
import { ReplayLink } from '../report/Evidence';
import { factMoment } from '../report/links';

/* The Defend stage's questions about the candidate's own coding work (app/agents/probe_planner.py), as
   staff see them: each with the facts of the work record it rests on and what a strong answer covers.
   The candidate hears the questions but never sees the record. `dark` for the full-screen workspace;
   `replayBase` (the replay page's path) links each fact to its moment in the replay. */

const THEME = {
  light: { title: 'text-slate-900', meta: 'text-slate-500', body: 'text-slate-600', id: 'text-slate-400', chip: 'bg-slate-100 text-slate-500', note: 'text-amber-800', pre: 'bg-slate-950 text-slate-300' },
  dark: { title: 'text-cream', meta: 'text-cream/45', body: 'text-cream/65', id: 'text-cream/40', chip: 'bg-white/[0.06] text-signal-300', note: 'text-signal-300', pre: 'bg-black/40 text-cream/70' },
};

/** One fact of the work record: its sentence, and a code change shown as code. With `replayBase`, a
    link to where it happened in the replay (`t0`, the stage's start, labels the link with a time). */
export function CitedFact({ fact, dark = false, replayBase = null, t0 = null }) {
  const t = dark ? THEME.dark : THEME.light;
  const [head, ...code] = (fact.text || 'not in the record').split('\n');
  const moment = replayBase ? factMoment(fact) : null;
  return (
    <li className={`text-[12px] ${t.body}`}>
      <span className={`font-mono text-[10px] px-1 mr-1.5 rounded ${t.chip}`}>{fact.id}</span>{head}
      {moment && <span className="ml-1.5 align-middle"><ReplayLink base={replayBase} moment={moment} t0={t0} dark={dark}
        label={moment.file && moment.at == null ? (moment.line ? `line ${moment.line}` : 'in the replay') : null} /></span>}
      {code.length > 0 && (
        <pre className={`mt-1 max-h-44 overflow-auto px-2.5 py-2 font-mono text-[11px] leading-[1.5] ${t.pre}`}>
          {code.map((line, i) => <span key={i} className={line.startsWith('+') ? 'text-emerald-300' : line.startsWith('-') ? 'text-rose-300' : ''}>{line}{'\n'}</span>)}
        </pre>
      )}
    </li>
  );
}

export default function DefendQuestions({ plan, dark = false, replayBase = null }) {
  const t = dark ? THEME.dark : THEME.light;
  const names = plan.competency_names || {};
  return (
    <div className="text-left">
      <p className={`text-[12px] ${plan.by === 'model' ? t.meta : t.note}`}>{plannedBy(plan)}</p>
      <ol className="mt-3 space-y-4">
        {(plan.probes || []).map(p => (
          <li key={p.id} className="grid grid-cols-[28px_1fr] gap-2">
            <span className={`font-mono text-[11px] pt-[2px] ${t.id}`}>{p.id}</span>
            <div className="min-w-0">
              <p className={`text-[13.5px] leading-snug ${t.title}`}>{p.text}</p>
              <p className={`mt-1 font-mono text-[10px] uppercase tracking-[0.1em] ${t.meta}`}>
                {[...new Set([KIND[p.kind] || p.kind, ...(p.competencies || []).map(c => names[c] || c)])].join(' · ')}
                {p.turns && (p.turns.length ? ` · answered in ${p.turns.map(n => `A${n}`).join(', ')}` : ' · not reached')}
              </p>
              {p.looks_for?.length > 0 && <p className={`mt-1.5 text-[12.5px] ${t.body}`}>A strong answer covers: {p.looks_for.join('; ')}</p>}
              {p.cites?.length > 0 && (
                <ul className="mt-1.5 space-y-1">{p.cites.map(c => <CitedFact key={c.id} fact={c} dark={dark} replayBase={replayBase} />)}</ul>
              )}
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}
