import React from 'react';
import { Card, relativeTime } from '../ui';
import { answersFact, preflightFacts } from './setupFacts';

/* How the candidate took the interview, for observers and reviewers: the accommodations the recruiter
   arranged, whether they spoke or typed (and why), and what the lobby's pre-flight check found
   (app/rooms/accommodations.py). Facts, never a rating: typed answers are rated like spoken ones. */

const ROLE = { hiring_manager: 'hiring manager', recruiter: 'recruiter', admin: 'admin' };

/** For the live monitor (dark). */
export function SetupLine({ accommodations, preflight, answerMode, typedReason, typedAnswers }) {
  const answers = answersFact({ answerMode, typedReason, typedAnswers });
  const facts = preflightFacts(preflight, answerMode === 'typed');
  if (!accommodations && !answers && !facts.length) return null;
  return (
    <div className="mt-4 space-y-1.5 text-[12.5px] leading-relaxed">
      {accommodations && (
        <p className="text-signal-100/90">
          <span className="font-mono text-[9.5px] uppercase tracking-[0.14em] text-signal-300 mr-2">Adjustments</span>
          {accommodations.labels.join(', ') || 'none'}{accommodations.note ? ` · “${accommodations.note}”` : ''}
        </p>
      )}
      {(answers || facts.length > 0) && (
        <p className="text-cream/60">
          <span className="font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40 mr-2">Pre-flight</span>
          {[answers && { text: answers }, ...facts].filter(Boolean).map((f, i) => (
            <span key={i} className={f.warn ? 'text-amber-300' : undefined}>{i > 0 && <span className="text-cream/25"> · </span>}{f.text}</span>
          ))}
        </p>
      )}
    </div>
  );
}

/** For the review page. `interview`: the interview as the scheduling list gives it. */
export default function SetupSummary({ interview }) {
  const acc = interview?.accommodations;
  const answers = answersFact({ answerMode: interview?.answer_mode, typedReason: interview?.typed_reason, typedAnswers: interview?.typed_answers });
  const facts = preflightFacts(interview?.preflight, interview?.answer_mode === 'typed');
  if (!acc && !answers && !facts.length) return null;
  return (
    <Card title="Setup and adjustments">
      <div className="space-y-3 text-sm">
        {acc ? (
          <div>
            <p className="text-slate-900"><span className="font-medium">Arranged:</span> {acc.labels.join(', ') || 'nothing'}{acc.extra_time ? ` (${acc.length_minutes} minutes in all)` : ''}</p>
            {acc.note && <p className="text-slate-600 mt-0.5">“{acc.note}”</p>}
            {acc.set_by?.name && <p className="text-xs text-slate-500 mt-0.5">Set by {acc.set_by.name}{acc.set_by.role ? ` (${ROLE[acc.set_by.role] || acc.set_by.role})` : ''}{acc.set_at ? `, ${relativeTime(acc.set_at)}` : ''}</p>}
          </div>
        ) : <p className="text-slate-500">No adjustments were arranged.</p>}
        {answers && <p className="text-slate-700">{answers}. Typed and spoken answers are rated the same way.</p>}
        {facts.length > 0 && (
          <div>
            <p className="text-xs font-medium text-slate-500">Pre-flight check</p>
            <ul className="mt-1 flex flex-wrap gap-1.5">
              {facts.map((f, i) => (
                <li key={i} className={`px-2 py-0.5 border text-xs ${f.warn ? 'bg-amber-50 text-amber-900 border-amber-700/20' : 'bg-slate-50 text-slate-600 border-slate-900/10'}`}>{f.text}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </Card>
  );
}
