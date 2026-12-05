import React, { useState } from 'react';
import { ShieldAlert, ShieldCheck, Undo2 } from 'lucide-react';
import { Card, relativeTime } from '../ui';
import { AnswerChip, ReplayLink } from './Evidence';
import { integrityDecision } from '../workspace/clients';

/* The integrity panel (app/rooms/integrity.py, docs/INTERVIEW_V2_PLAN.md §6): what the interview page and
   the editor noted, as flags for a person to decide on. A flag never changes the rating. An open medium
   or high flag keeps the report in "needs review" until someone marks it "not a concern" or "a concern";
   a decision is asked for again if the flag changes afterwards. Each flag links to its moments: the
   question that was on screen, or the replay of the coding stage. */

const SEVERITY = {
  high: 'bg-rose-50 text-rose-800 border-rose-700/20',
  medium: 'bg-amber-50 text-amber-900 border-amber-700/20',
  low: 'bg-slate-50 text-slate-600 border-slate-900/10',
};
const ROLE = { hiring_manager: 'hiring manager', recruiter: 'recruiter', admin: 'admin' };
const DECIDED = { cleared: 'not a concern', confirmed: 'a concern' };

const CHECKED = {
  window: { recorded: 'recorded' },
  fullscreen: { used: 'asked for', refused: 'their browser refused it', unavailable: 'their browser can’t do it', never: 'never entered' },
  screen: { checked: 'checked', unsupported: 'their browser can’t tell' },
};

/** "Checked: …" for the panel's footer, from the report's `checks`. */
function checkedParts(checks = {}) {
  const parts = [`leaving the page or window (${CHECKED.window[checks.window] || 'nothing recorded'})`];
  parts.push(`a second screen (${CHECKED.screen[checks.screen] || 'nothing recorded'})`);
  if (checks.fullscreen) parts.push(`full screen in the coding exercise (${CHECKED.fullscreen[checks.fullscreen] || 'nothing recorded'})`);
  if (checks.editor) {
    parts.push('pastes and typing speed in the editor');
    parts.push(`strong code they couldn’t explain (${checks.explanation ? 'checked' : 'once the evaluation is done'})`);
  }
  if (checks.typed_answers) parts.push(`pastes into their ${checks.typed_answers} typed answer${checks.typed_answers === 1 ? '' : 's'}`);
  return parts;
}

function Items({ flag, replayBase, t0, onShowAnswer }) {
  const section = flag.items.find(i => i.section)?.section;
  return (
    <>
      <ul className="mt-2 space-y-1">
        {flag.items.map((item, i) => (
          <li key={i} className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px] text-slate-700">
            {(flag.stage === 'fix' || flag.stage === 'build') && item.at_ms != null && replayBase
              ? <ReplayLink base={replayBase} moment={{ at: item.at_ms, ...(item.file ? { file: item.file } : {}) }} t0={t0} label={item.text} />
              : <span>{item.text}</span>}
            {item.turn != null && (
              <span className="inline-flex items-center gap-1 text-[11.5px] text-slate-500">{item.answer ? 'the answer' : 'question on screen'} <AnswerChip turn={item.turn} onShow={onShowAnswer} /></span>
            )}
          </li>
        ))}
        {flag.more > 0 && <li className="text-[12px] text-slate-500">and {flag.more} more</li>}
      </ul>
      {section && (
        <button type="button" onClick={() => document.getElementById(section)?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
          className="mt-1.5 text-[12px] text-brand-700 hover:underline underline-offset-2">Read the Defend answers</button>
      )}
    </>
  );
}

function Decision({ flag, busy, onDecide }) {
  const [note, setNote] = useState('');
  const r = flag.review;
  if (flag.status !== 'open') {
    return (
      <div className="mt-3 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12px] text-slate-600">
        <span className={`inline-flex items-center gap-1 font-medium ${flag.status === 'cleared' ? 'text-emerald-700' : 'text-rose-700'}`}>
          {flag.status === 'cleared' ? <ShieldCheck size={13} /> : <ShieldAlert size={13} />}Marked {DECIDED[flag.status]}
        </span>
        <span>by {r?.by?.name || 'a reviewer'}{r?.by?.role ? ` (${ROLE[r.by.role] || r.by.role})` : ''}{r?.at ? `, ${relativeTime(r.at)}` : ''}</span>
        {r?.note && <span className="text-slate-500">“{r.note}”</span>}
        <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={() => onDecide('open', '')}><Undo2 size={12} /> Undo</button>
      </div>
    );
  }
  return (
    <div className="mt-3">
      {r?.stale && (
        <p className="mb-2 text-[12px] text-amber-800">{r.by?.name || 'A reviewer'} marked this {DECIDED[r.decision] || r.decision}, but the flag has changed since, so it needs a decision again.</p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <input className="input h-8 text-[12.5px] flex-1 min-w-[200px]" value={note} maxLength={500} onChange={e => setNote(e.target.value)}
          placeholder="What you checked (optional)" aria-label={`Note on: ${flag.title}`} />
        <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => onDecide('cleared', note)}>Not a concern</button>
        <button type="button" className="btn btn-danger btn-sm" disabled={busy} onClick={() => onDecide('confirmed', note)}>A concern</button>
      </div>
    </div>
  );
}

/** The panel on the review page. `report`: GET /api/rooms/:id/integrity; `onChange` gets the report as it
    stands after a decision. */
export default function IntegrityPanel({ roomId, report, onChange, onShowAnswer = null }) {
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState('');
  if (!report) return null;
  const flags = report.flags || [];
  const s = report.summary || {};
  const decide = async (flag, decision, note) => {
    setBusy(flag.id);
    setError('');
    try { onChange?.(await integrityDecision(roomId, flag.id, decision, note)); } catch (e) { setError(e.message); } finally { setBusy(null); }
  };
  const status = s.open ? `${s.open} flag${s.open === 1 ? '' : 's'} to decide on` : flags.length ? 'Nothing left to decide' : 'Nothing flagged';
  return (
    <Card id="integrity" title="Integrity" bodyClassName="p-0"
      description="What the interview page and the editor noted. A flag never changes the rating; a medium or high one waits for a person to decide."
      actions={<span className={`font-mono text-[10px] uppercase tracking-[0.1em] whitespace-nowrap ${s.open ? 'text-amber-700' : 'text-slate-500'}`}>{report.live ? 'Live · ' : ''}{status}</span>}>
      {flags.length === 0 && <p className="px-5 py-4 text-[13px] text-slate-600">Nothing was flagged.</p>}
      {flags.map(f => (
        <div key={f.id} id={`integrity-${f.id}`} className="px-5 py-4 border-t border-slate-100 first:border-t-0">
          <p className="flex flex-wrap items-center gap-2 text-[13.5px] font-medium text-slate-900">
            <span className={`font-mono text-[9.5px] uppercase tracking-[0.1em] px-1.5 py-[1px] rounded border ${SEVERITY[f.severity]}`}>{f.severity}</span>
            {f.title}
          </p>
          <p className="mt-1 text-[12.5px] text-slate-700">{f.summary}. <span className="text-slate-500">{f.detail}</span></p>
          <Items flag={f} replayBase={`/manager/review/${roomId}/replay`} t0={report.fix_began_ms} onShowAnswer={onShowAnswer} />
          <Decision flag={f} busy={busy === f.id} onDecide={(decision, note) => decide(f, decision, note)} />
        </div>
      ))}
      {error && <p className="px-5 py-2 border-t border-slate-100 text-[12px] text-rose-700">{error}</p>}
      <p className="px-5 py-3 border-t hairline text-[11.5px] leading-relaxed text-slate-500">
        Checked: {checkedParts(report.checks).join(' · ')}. Not checked: a camera, or answers read from somewhere else.
      </p>
    </Card>
  );
}

/** The observer console's live view (dark): what has been flagged so far. Decisions are made on the report. */
export function IntegrityLive({ report }) {
  if (!report) return null;
  const flags = report.flags || [];
  return (
    <div className="mt-5 border-t border-white/[0.08] pt-4">
      <p className="font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40 flex flex-wrap gap-x-3">
        <span>Integrity</span>
        <span className="normal-case tracking-normal font-sans text-[11.5px] text-cream/45">{flags.length ? 'Flags go to the report for a person to decide on.' : 'Nothing noted so far.'}</span>
      </p>
      {flags.length > 0 && (
        <ul className="mt-2.5 space-y-1.5">
          {flags.map(f => (
            <li key={f.id} className="grid grid-cols-[52px_1fr] gap-2 text-[12.5px] items-start">
              <span className={`font-mono text-[9.5px] uppercase tracking-[0.1em] pt-[3px] ${f.severity === 'high' ? 'text-rose-300' : f.severity === 'medium' ? 'text-amber-300' : 'text-cream/40'}`}>{f.severity}</span>
              <span className="text-cream/75">{f.title}<span className="block text-[11.5px] text-cream/45 mt-0.5">{f.summary}</span></span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
