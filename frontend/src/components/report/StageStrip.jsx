import React from 'react';
import { Card } from '../ui';
import { minutesBetween } from './links';

/* The interview's stages in order (app/rooms/stages.py): how long each took, what it showed, and a
   jump to its evidence further down the page (#stage-<type>). */

const TONE = { talk: 'bg-sky-500', read: 'bg-violet-500', fix: 'bg-brand-500', build: 'bg-amber-500', defend: 'bg-emerald-500', close: 'bg-slate-400' };
const ENDED = {
  time_up: 'time ran out', candidate_done: 'they finished early', required_done: 'its work was done', completed: 'completed',
  candidate_ended: 'the candidate ended the interview', abandoned: 'the candidate left', no_response: 'no response',
};

const fmt = (m) => (m == null ? '' : m < 1 ? `${Math.max(1, Math.round(m * 60))}s` : `${Math.round(m)} min`);

/** `outcomes`: a short line per stage type; `sections`: the stage types with a card to jump to. */
export default function StageStrip({ stages = [], outcomes = {}, sections = [] }) {
  const ran = stages.filter(s => s.started_at);
  if (ran.length < 2) return null;
  const minutes = stages.map(s => (s.started_at ? minutesBetween(s.started_at, s.ended_at) : null));
  const total = minutes.reduce((a, m) => a + (m || 0), 0) || 1;
  // Fix and Build share one workspace, so Build's evidence is in the coding exercise card.
  const jump = (type) => document.getElementById(`stage-${type === 'build' ? 'fix' : type}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  return (
    <Card title="Interview stages" description="In order, with what each showed. Pick a stage to see its evidence.">
      <div className="flex gap-0.5 h-2 rounded-[2px] overflow-hidden" aria-hidden>
        {stages.map((s, i) => minutes[i] ? <span key={s.id} className={TONE[s.type] || 'bg-slate-400'} style={{ flex: `${minutes[i] / total} 1 0` }} /> : null)}
      </div>
      <ol className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {stages.map((s, i) => {
          const body = (
            <>
              <span className="flex items-center gap-1.5 text-[13px] font-medium text-slate-900">
                <span className={`w-2 h-2 rounded-full shrink-0 ${s.started_at ? TONE[s.type] || 'bg-slate-400' : 'bg-slate-200'}`} />
                {i + 1}. {s.label}
                <span className="ml-auto font-normal text-[11.5px] tabular-nums text-slate-500">{fmt(minutes[i])}</span>
              </span>
              <span className="block mt-0.5 text-[12px] leading-snug text-slate-500">
                {!s.started_at ? 'Not reached' : outcomes[s.type] || (s.end_reason ? `Ended: ${ENDED[s.end_reason] || s.end_reason.replace(/_/g, ' ')}` : '')}
              </span>
            </>
          );
          return (
            <li key={s.id}>
              {s.started_at && sections.includes(s.type)
                ? <button type="button" onClick={() => jump(s.type)} className="w-full h-full text-left rounded-lg border border-slate-200 hover:border-slate-400 px-3 py-2 transition-colors">{body}</button>
                : <div className={`h-full rounded-lg border border-dashed border-slate-200 px-3 py-2 ${s.started_at ? '' : 'opacity-60'}`}>{body}</div>}
            </li>
          );
        })}
      </ol>
    </Card>
  );
}
