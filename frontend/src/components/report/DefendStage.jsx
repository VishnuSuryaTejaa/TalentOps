import React from 'react';
import { CheckCircle2, CircleSlash, ChevronDown } from 'lucide-react';
import { CitedFact } from '../workspace/DefendQuestions';
import { plannedBy, PROBE_KIND } from '../workspace/defendPlan';
import { AnswerRow } from './Evidence';

/* The Defend stage on the review page: each question planned from the record of the candidate's
   coding work, the facts it rests on (each linked to its moment in the replay), what a strong answer
   covers, and the candidate's answers as asked (with their follow-ups). The first PREVIEW questions
   show; `expanded` shows them all and `onToggle` (when given) adds the control that switches. */

const PREVIEW = 2;

export default function DefendStage({ plan, answers = [], mark = null, replayBase = null, t0 = null, notes = null, expanded = true, onToggle = null }) {
  const names = plan.competency_names || {};
  const byProbe = {};
  for (const row of answers) (byProbe[row.probe] = byProbe[row.probe] || []).push(row);
  const planned = new Set((plan.probes || []).map(p => p.id));
  const other = answers.filter(row => !planned.has(row.probe));
  const probes = plan.probes || [];
  const all = expanded || !onToggle || probes.length <= PREVIEW;
  return (
    <div>
      <p className="px-5 pt-3.5 pb-1 text-caption text-slate-600">{plannedBy(plan)} The candidate heard the questions; they never saw the record.</p>
      {(all ? probes : probes.slice(0, PREVIEW)).map(p => {
        const rows = byProbe[p.id] || [];
        return (
          <div key={p.id} className="border-t border-slate-100 first-of-type:border-t-0">
            <div className="px-5 pt-4 pb-1">
              <p className="eyebrow text-slate-600">
                {[...new Set([p.id, PROBE_KIND[p.kind] || p.kind, ...(p.competencies || []).map(c => names[c] || c)])].join(' · ')}
                {!rows.length && <span className="ml-1.5 normal-case font-normal tracking-normal text-amber-700">· not reached</span>}
              </p>
              <p className="mt-1 text-ui text-slate-800"><span className="text-slate-500">Planned: </span>{p.text}</p>
              {p.looks_for?.length > 0 && <p className="mt-1 text-ui text-slate-600"><span className="text-slate-600">A strong answer covers:</span> {p.looks_for.join('; ')}</p>}
              {p.cites?.length > 0 && (
                <ul className="mt-1.5 space-y-1">{p.cites.map(c => <CitedFact key={c.id} fact={c} replayBase={replayBase} t0={t0} />)}</ul>
              )}
            </div>
            {rows.map(row => (
              <AnswerRow key={row.question_number} row={row} mark={mark} label={row.kind === 'follow_up' ? 'Follow-up:' : 'Asked:'}>
                {notes?.(row)}
              </AnswerRow>
            ))}
          </div>
        );
      })}
      {all && other.map(row => (
        <AnswerRow key={row.question_number} row={row} mark={mark} label={row.kind === 'follow_up' ? 'Follow-up:' : 'Asked:'}>{notes?.(row)}</AnswerRow>
      ))}
      {onToggle && probes.length > PREVIEW && (
        <button type="button" onClick={onToggle} aria-expanded={all}
          className="w-full px-5 py-3 border-t border-slate-100 flex items-center justify-center gap-1.5 text-ui font-medium text-slate-700 hover:bg-slate-50">
          <ChevronDown size={15} className={`transition-transform ${all ? 'rotate-180' : ''}`} aria-hidden="true" />
          {all ? 'Show fewer' : `Show all ${probes.length} questions`}
        </button>
      )}
      {plan.judges?.length > 0 && (
        <p className="px-5 py-3 border-t hairline flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-slate-600">Judges of these answers:
          {plan.judges.map(j => (
            <span key={j.judge} className="inline-flex items-center gap-1 font-mono text-micro" title={j.status === 'ok' ? `${j.dropped || 0} unverifiable quote(s) dropped` : j.error}>
              {j.status === 'ok' ? <CheckCircle2 size={11} className="text-emerald-600" /> : <CircleSlash size={11} className="text-rose-500" />}{(j.model || j.judge).replace(/^.*\//, '')}
            </span>
          ))}
        </p>
      )}
    </div>
  );
}
