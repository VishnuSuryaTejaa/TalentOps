import React from 'react';
import { Play, CheckCircle2, CircleDashed, Sparkles } from 'lucide-react';
import { Link } from '../lib/router';
import { Card } from './ui';
import GradingSummary from './workspace/GradingSummary';
import { assistantFacts, latestHypotheses } from './workspace/assistantFacts';
import HowTheyWorked from './report/HowTheyWorked';

const times = (n) => (n === 1 ? 'once' : n === 2 ? 'twice' : `${n} times`);

/** How the candidate used the AI assistant, for a coding stage with no log to analyse (it never started). */
function AssistantUse({ assistant, rated }) {
  const facts = assistantFacts(assistant);
  if (!facts.length) return null;
  const hyps = latestHypotheses(assistant);
  return (
    <div className="mt-4 border-t border-slate-900/[0.07] pt-3">
      <p className="text-[11px] font-semibold uppercase tracking-[0.08em] text-slate-500 flex items-center gap-1.5"><Sparkles size={12} className="text-signal-500" /> AI assistant</p>
      <p className="mt-1.5 text-[12.5px] leading-relaxed text-slate-600">{facts.join(' ')}</p>
      {hyps.length > 0 && (
        <ul className="mt-2 space-y-1 text-[12.5px] text-slate-700">
          {hyps.map(h => <li key={h.ticket}><span className="font-mono text-[11px] text-slate-400 mr-1.5">T{h.ticket}</span>“{h.text}”{h.revised ? <span className="text-slate-400"> (revised {h.revised === 1 ? 'once' : `${h.revised} times`})</span> : null}</li>)}
        </ul>
      )}
      <p className="mt-2 text-[11.5px] text-slate-400">
        {rated?.rating != null ? `Judgment with AI: ${Number(rated.rating).toFixed(Number.isInteger(Number(rated.rating)) ? 0 : 1)}/4, rated from their answers about it in Defend (see Competencies). ` : 'Not rated in this interview. '}
        The replay shows each exchange and what they did with it.
      </p>
    </div>
  );
}

/** The coding stage on the review page (the Fix stage's card): the final hidden grading (or, until the
    interview is evaluated, the tickets as they stood), every test run and submission, time per ticket,
    how they tested and used the AI assistant, pastes and pauses, each linked to its moment in the
    replay. `summary`: GET /api/rooms/{id}/replay?summary=true. `aiJudgment`: the evaluation's
    "Judgment with AI" row, when Defend rated it. */
export default function CodingExercise({ roomId, summary: s, aiJudgment = null, id }) {
  if (!s) return null;
  const base = `/manager/review/${roomId}/replay`;
  const tests = s.runs.filter(r => r.kind === 'tests');
  const submits = s.runs.filter(r => r.kind === 'submit');
  return (
    <Card id={id} title="Coding exercise" description={`${s.task.title} · the Fix stage`}
      actions={<Link to={base} className="btn btn-secondary btn-sm"><Play size={13} /> Watch the replay</Link>}>
      {s.grading ? <GradingSummary grading={s.grading} changed={s.final?.changed} /> : (
        <>
          <p className="mb-3 text-[12.5px] text-slate-500">
            {s.closed ? 'The final code is graded with the hidden tests when the interview is evaluated.' : 'The coding stage is still running.'}
          </p>
          <ol className="space-y-2">
            {s.tickets.map(t => (
              <li key={t.n} className="flex items-start gap-3 text-[13px]">
                {t.status === 'done' ? <CheckCircle2 size={15} className="text-emerald-600 mt-0.5 shrink-0" /> : <CircleDashed size={15} className="text-slate-400 mt-0.5 shrink-0" />}
                <span className="flex-1"><span className="text-slate-900">{t.ticket_title}</span>
                  <span className="block text-[12px] text-slate-500">Bug: {t.bug_title} · difficulty {t.difficulty} · {t.status === 'done' ? 'fixed' : t.status.replace(/_/g, ' ')}</span></span>
              </li>
            ))}
          </ol>
          {!s.behavior && (
            <p className="mt-3 text-[12.5px] text-slate-600">
              {tests.length ? `Ran the tests ${times(tests.length)}` : 'Never ran the tests'} · submitted {submits.length} fix{submits.length === 1 ? '' : 'es'}
              {submits.some(r => r.regressions) ? ' · one submission broke something else' : ''}
              {s.final?.changed?.length ? ` · changed ${s.final.changed.join(', ')}` : ''}
            </p>
          )}
        </>
      )}
      {s.behavior ? <HowTheyWorked worked={s.behavior} base={base} assistant={s.assistant} rated={aiJudgment} />
        : <AssistantUse assistant={s.assistant} rated={aiJudgment} />}
    </Card>
  );
}
