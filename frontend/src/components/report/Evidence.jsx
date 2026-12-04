import React from 'react';
import { Play } from 'lucide-react';
import { Link } from '../../lib/router';
import { clock, replayHref } from './links';

/* The report's links to its evidence (docs/INTERVIEW_V2_PLAN.md, C14): answer chips that open the answer
   in the transcript with the quoted words marked, and links that open the replay at a moment. */

/** "A6": shows answer 6 in the transcript, with `span` ({start, end}) marked. The quotes show on hover. */
export function AnswerChip({ turn, span = null, quotes = [], onShow = null }) {
  const said = quotes.filter(Boolean).map(q => `“${q}”`).join('\n');
  const cls = 'font-mono text-[10px] px-1 rounded bg-slate-100 text-slate-600';
  if (!onShow) return <span title={said || undefined} className={cls}>A{turn}</span>;
  return (
    <button type="button" onClick={() => onShow({ turn, ...(span || {}) })}
      title={`${said ? `${said}\n` : ''}Show answer ${turn} in the transcript`}
      className={`${cls} hover:bg-brand-50 hover:text-brand-800 hover:underline underline-offset-2`}>A{turn}</button>
  );
}

/** Opens the coding stage's replay at a moment. Labelled with `label` and, when `t0` (the stage's
    start) is known, the time into the stage. */
export function ReplayLink({ base, moment, t0 = null, label = null, dark = false }) {
  if (!base || !moment) return null;
  const time = moment.at != null && t0 != null ? clock(moment.at - t0) : null;
  const text = [label, time].filter(Boolean).join(' · ') || 'replay';
  return (
    <Link to={replayHref(base, moment)} title="Open the replay at this moment"
      className={`inline-flex items-center gap-1 h-[18px] px-1.5 rounded border font-mono text-[10.5px] tabular-nums whitespace-nowrap ${dark
        ? 'border-white/15 text-cream/70 hover:border-white/35 hover:text-cream'
        : 'border-slate-200 text-slate-600 hover:border-brand-400 hover:text-brand-800'}`}>
      <Play size={8} className="shrink-0" aria-hidden />{text}
    </Link>
  );
}

/** An answer's text with a quoted span marked. */
export function AnswerText({ text, mark = null }) {
  const ok = mark && Number.isInteger(mark.start) && Number.isInteger(mark.end) && mark.start < mark.end && mark.end <= text.length;
  if (!ok) return text;
  return <>{text.slice(0, mark.start)}<mark className="rounded-sm bg-amber-200/80 px-0.5 -mx-0.5 text-slate-900">{text.slice(mark.start, mark.end)}</mark>{text.slice(mark.end)}</>;
}

/** One question and the candidate's answer, anchored (#answer-<turn>) for the report's links. `mark`:
    the answer a link opened ({turn, start, end}); its quoted words are marked. */
export function AnswerRow({ row, label = null, mark = null, children = null }) {
  const turn = row.question_number;
  const marked = mark && mark.turn === turn ? mark : null;
  return (
    <div id={`answer-${turn}`} className={`px-5 py-4 space-y-2 transition-colors duration-700 ${marked ? 'bg-amber-50/70' : ''}`}>
      <p className="text-sm font-medium text-slate-900">{label && <span className="text-slate-400 mr-1">{label}</span>}{row.question}</p>
      <p className="text-sm text-slate-700 bg-slate-50 rounded-lg px-3 py-2 border border-slate-100">
        <span className="font-mono text-[10px] px-1 mr-1.5 rounded bg-white border border-slate-200 text-slate-500">A{turn}</span>
        {row.candidate_answer ? <AnswerText text={row.candidate_answer} mark={marked} /> : <span className="italic text-slate-400">No answer</span>}
      </p>
      {children}
    </div>
  );
}
