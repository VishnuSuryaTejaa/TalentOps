import React, { useEffect, useRef, useState } from 'react';
import { LifeBuoy, X, Check, ArrowUpRight, MessageSquare } from 'lucide-react';
import { API_BASE } from '../lib/api';
import { technicalContext, describeContext } from '../lib/errorLog';
import { markWritten } from '../lib/messages';

/* The interview room's line to the hiring team (app/api/routes/messages.py; the room id is the key):
   "Need help?" in the header in the lobby, during the interview and at the end; a banner when the team
   replies; and the candidate's rating of the interview on the end screen. Dark screens only. */

// [id, label, hint]. A problem report's hint is what to try first; a request's hint says what helps.
// The ids and the reports match app/services/threads.py (ROOM_CHOICES).
const CHOICES = {
  lobby: [
    ['adjustment', 'I need an adjustment', 'For example extra time, or typing instead of speaking. You don’t have to explain why, only what would help.'],
    ['timing', 'I can’t make this time', 'Tell us which days and times suit you.'],
    ['device', 'My microphone or speaker isn’t working', 'Run the checks on this page again. If they still fail, tell us here.'],
    ['question', 'A question about the interview'],
    ['other', 'Something else'],
  ],
  live: [
    ['cant_hear', 'I can’t hear the interviewer', 'Check your volume. Each question is also written on screen, and Repeat plays it again.'],
    ['not_heard', 'My answers aren’t being picked up', 'You can type your answer instead: press Type.'],
    ['unclear', 'A question didn’t make sense', 'Say what you understood and answer that. The hiring team sees this report next to your answer.'],
    ['workspace', 'The coding workspace isn’t working'],
    ['other', 'Something else'],
  ],
  ended: [
    ['problem', 'Something went wrong in the interview'],
    ['question', 'A question'],
    ['other', 'Something else'],
  ],
};
const REPORTS = { lobby: ['device'], live: ['cant_hear', 'not_heard', 'unclear', 'workspace', 'other'], ended: ['problem'] };
const TITLE = { lobby: 'Contact the hiring team', live: 'Report a problem', ended: 'Contact the hiring team' };

export function HelpButton({ onClick, compact = false }) {
  return (
    <button type="button" onClick={onClick} aria-haspopup="dialog" aria-label="Need help?"
      className="h-8 px-3 inline-flex items-center gap-1.5 border border-white/15 text-cream/80 hover:text-cream hover:border-white/35 text-caption font-medium transition-colors">
      <LifeBuoy size={13} /><span className={compact ? 'hidden sm:inline' : ''}>Need help?</span>
    </button>
  );
}

/** The sheet behind "Need help?", mounted while it is open (each opening starts afresh). `pick` preselects a
    choice (the lobby's "Tell the hiring team"). */
export function HelpSheet({ pick: initialPick = null, onClose, roomId, phase, hasCoding, turn, answerMode, onSent }) {
  const [pick, setPick] = useState(initialPick);
  const [text, setText] = useState('');
  const [withDetails, setWithDetails] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [sent, setSent] = useState(null);
  const panel = useRef(null);
  // The room re-renders many times a second (the microphone level): the latest onClose is read through a
  // ref, so the sheet is set up once and the focus never moves while the candidate is writing.
  const close = useRef(onClose);
  useEffect(() => { close.current = onClose; });

  useEffect(() => {
    const opener = document.activeElement;
    const onKey = (e) => {
      if (e.key === 'Escape') close.current();
      if (e.key === 'Tab' && panel.current) {                    // keep the focus inside the sheet
        const items = [...panel.current.querySelectorAll('button, input, textarea, a[href]')].filter(el => !el.disabled);
        if (!items.length) return;
        const first = items[0], last = items[items.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    };
    window.addEventListener('keydown', onKey);
    const focus = setTimeout(() => panel.current?.querySelector('input:checked, input, textarea')?.focus(), 30);
    return () => {
      clearTimeout(focus);
      window.removeEventListener('keydown', onKey);
      if (opener && document.contains(opener)) opener.focus?.();
    };
  }, []);

  const choices = CHOICES[phase].filter(([id]) => id !== 'workspace' || hasCoding);
  const chosen = choices.find(([id]) => id === pick);
  const isReport = REPORTS[phase].includes(pick);
  const needsText = pick && (!isReport || pick === 'other');
  const details = isReport ? technicalContext({ answer_mode: answerMode }) : null;

  const send = async (e) => {
    e.preventDefault();
    if (!pick) return setError('Choose what you need help with.');
    if (needsText && text.trim().length < 2) return setError('Tell us a little more, so the hiring team can help.');
    setBusy(true); setError('');
    try {
      const res = await fetch(`${API_BASE}/api/rooms/${roomId}/messages`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ phase, category: pick, text, turn: turn || null, context: details && withDetails ? details : null }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'We couldn’t send that. Please try again.');
      markWritten(roomId);
      setSent({ ...data, isReport });
      onSent?.(data);
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-end sm:items-center justify-center sm:p-6" role="dialog" aria-modal="true" aria-labelledby="help-title">
      <div className="absolute inset-0 bg-ink/75 backdrop-blur-[2px] animate-fade-in" onClick={onClose} />
      {/* The title and the send button stay in view; only the middle scrolls on a short screen. */}
      <div ref={panel} className="relative w-full sm:max-w-lg max-h-[92vh] flex flex-col bg-ink-2 border border-white/10 sm:rounded-[16px] rounded-t-[16px] text-cream animate-fade-up">
        <header className="shrink-0 flex items-center justify-between gap-4 px-6 h-14 border-b border-white/[0.08]">
          <h2 id="help-title" className="text-title font-semibold">{sent ? 'Sent' : TITLE[phase]}</h2>
          <button type="button" onClick={onClose} className="w-8 h-8 inline-flex items-center justify-center text-cream/60 hover:text-cream" aria-label="Close"><X size={16} /></button>
        </header>

        {sent ? (
          <div className="px-6 py-6 overflow-y-auto">
            <p className="flex items-start gap-3 text-body leading-relaxed text-cream/80">
              <Check size={18} className="mt-0.5 shrink-0 text-emerald-400" />
              {sent.isReport && phase !== 'lobby'
                ? 'The hiring team sees this next to your answers, so they can take it into account. If they reply, it appears at the top of this page.'
                : 'The hiring team will read it and reply. Their reply appears at the top of this page while it is open, and on your private page.'}
            </p>
            {sent.link && (
              <a href={sent.link} target="_blank" rel="noreferrer" className="mt-5 inline-flex items-center gap-1.5 text-ui font-medium text-signal-300 hover:text-cream">
                <MessageSquare size={13} /> Your private page for this conversation <ArrowUpRight size={13} />
              </a>
            )}
            <div className="mt-6 flex justify-end">
              <button type="button" onClick={onClose} className="h-10 px-4 bg-cream text-ink text-ui font-medium hover:bg-white transition-colors">{phase === 'live' ? 'Back to the interview' : 'Close'}</button>
            </div>
          </div>
        ) : (
          <form onSubmit={send} className="flex flex-col min-h-0" noValidate>
            <div className="min-h-0 overflow-y-auto px-6 py-5 space-y-5">
              <fieldset>
                <legend className="text-ui text-cream/80 mb-3">{phase === 'live' ? 'What’s wrong? The interview keeps going while you write.' : 'What do you need?'}</legend>
                <div className="space-y-1.5">
                  {choices.map(([id, label]) => (
                    <label key={id} className={`flex items-center gap-3 px-3.5 py-2.5 border cursor-pointer text-ui transition-colors ${pick === id ? 'border-brand-500 bg-white/[0.05] text-cream' : 'border-white/10 text-cream/80 hover:border-white/25'}`}>
                      <input type="radio" name="help-choice" value={id} checked={pick === id} onChange={() => { setPick(id); setError(''); }} className="accent-brand-500" />
                      {label}
                    </label>
                  ))}
                </div>
              </fieldset>
              {chosen?.[2] && (
                <p className="text-ui leading-relaxed text-cream/80 border-l-2 border-signal-400/50 pl-3">
                  {isReport && <><span className="text-signal-300 font-medium">Try this first:</span>{' '}</>}
                  {chosen[2]}
                </p>
              )}
              {pick && (
                <div>
                  <label htmlFor="help-text" className="block text-ui text-cream/80 mb-1.5">{needsText ? 'Your message' : 'Anything to add? (optional)'}</label>
                  <textarea id="help-text" rows={3} maxLength={4000} value={text} onChange={e => setText(e.target.value)}
                    className="w-full bg-ink border border-white/15 focus:border-white/40 outline-none px-3 py-2 text-body text-cream placeholder:text-cream/60" />
                </div>
              )}
              {details && (
                <div className="text-caption text-cream/60">
                  <label className="flex items-start gap-2.5 text-ui text-cream/80 cursor-pointer">
                    <input type="checkbox" checked={withDetails} onChange={e => setWithDetails(e.target.checked)} className="mt-[3px] accent-brand-500" />
                    Include technical details, so the team can find the problem
                  </label>
                  <dl className="mt-1.5 ml-6 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
                    {describeContext(details).map(([k, v]) => <React.Fragment key={k}><dt>{k}</dt><dd className="text-cream/80 break-words">{v}</dd></React.Fragment>)}
                  </dl>
                </div>
              )}
            </div>
            <div className="shrink-0 px-6 py-4 border-t border-white/[0.08]">
              {error && <p className="mb-3 text-ui text-rose-300" role="alert">{error}</p>}
              <div className="flex items-center justify-between gap-3">
                <span className="text-caption text-cream/60">Only the hiring team sees this.</span>
                <button type="submit" disabled={busy || !pick} className="shrink-0 whitespace-nowrap h-10 px-4 bg-cream text-ink text-ui font-medium hover:bg-white transition-colors disabled:cursor-not-allowed disabled:bg-white/20 disabled:text-cream/60">
                  {busy ? 'Sending' : 'Send to the hiring team'}
                </button>
              </div>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}

/** A reply from the hiring team, shown over the page until dismissed. Polls only once the candidate has
    written something (nobody can reply before that). */
export function TeamReplyBanner({ roomId, active }) {
  const seenKey = `talentops.room.${roomId}.seen`;
  const [replies, setReplies] = useState([]);
  const [seen, setSeen] = useState(() => { try { return JSON.parse(sessionStorage.getItem(seenKey) || '[]'); } catch { return []; } });
  useEffect(() => {
    if (!active) return undefined;
    let alive = true;
    const get = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/rooms/${roomId}/messages`);
        if (!res.ok) return;
        const data = await res.json();
        if (alive) setReplies((data.thread?.messages || []).filter(m => m.by === 'team'));
      } catch { /* offline: the next poll tries again */ }
    };
    get();
    const t = setInterval(() => { if (document.visibilityState === 'visible') get(); }, 20000);
    return () => { alive = false; clearInterval(t); };
  }, [roomId, active]);

  const latest = [...replies].reverse().find(m => !seen.includes(m.id));
  if (!latest) return null;
  const dismiss = () => {
    const next = [...seen, ...replies.map(m => m.id)];
    setSeen(next);
    try { sessionStorage.setItem(seenKey, JSON.stringify(next)); } catch { /* private mode */ }
  };
  return (
    <div className="fixed top-[72px] inset-x-0 z-40 flex justify-center px-4 pointer-events-none">
      <div role="status" aria-live="polite" className="pointer-events-auto w-full max-w-xl border border-signal-400/40 bg-ink-2/95 backdrop-blur-md px-5 py-4 animate-fade-up">
        <div className="flex items-start gap-3">
          <MessageSquare size={16} className="mt-0.5 shrink-0 text-signal-300" />
          <div className="flex-1 min-w-0">
            <p className="text-caption font-medium text-signal-300">Reply from the hiring team{latest.name ? ` · ${latest.name}` : ''}</p>
            <p className="mt-1 text-body text-cream whitespace-pre-wrap break-words">{latest.text}</p>
          </div>
          <button type="button" onClick={dismiss} className="-mr-1 w-8 h-8 inline-flex items-center justify-center text-cream/60 hover:text-cream" aria-label="Dismiss the reply"><X size={15} /></button>
        </div>
      </div>
    </div>
  );
}

const RATINGS = [[1, 'Very poor'], [2, 'Poor'], [3, 'Okay'], [4, 'Good'], [5, 'Very good']];

/** "How was this interview?": for the people who run the system, kept apart from the application. */
export function RateInterview({ roomId }) {
  const [rating, setRating] = useState(0);
  const [text, setText] = useState('');
  const [state, setState] = useState('idle');          // idle | sending | done
  const [error, setError] = useState('');
  const send = async (e) => {
    e.preventDefault();
    if (!rating) return;
    setState('sending'); setError('');
    try {
      const res = await fetch(`${API_BASE}/api/rooms/${roomId}/feedback`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rating, text }),
      });
      if (!res.ok) throw new Error('We couldn’t send your rating. Please try again.');
      setState('done');
    } catch (err) { setError(err.message); setState('idle'); }
  };
  if (state === 'done') {
    return <p className="mt-10 flex items-center justify-center gap-2 text-ui text-cream/80"><Check size={15} className="text-emerald-400" /> Thank you for telling us.</p>;
  }
  return (
    <form onSubmit={send} className="mt-10 pt-8 border-t border-white/[0.08] text-left">
      <fieldset>
        <legend className="text-title font-medium text-cream">How was this interview?</legend>
        <div className="mt-3 grid grid-cols-5 gap-1.5">
          {RATINGS.map(([value, label]) => (
            <label key={value} className={`flex items-center justify-center text-center min-h-11 px-1.5 py-2 border cursor-pointer text-caption font-medium transition-colors ${rating === value ? 'border-brand-500 bg-white/[0.06] text-cream' : 'border-white/12 text-cream/80 hover:border-white/30'}`}>
              <input type="radio" name="rating" value={value} checked={rating === value} onChange={() => setRating(value)} className="sr-only" />
              {label}
            </label>
          ))}
        </div>
      </fieldset>
      {rating > 0 && (
        <div className="mt-4 animate-fade-in">
          <label htmlFor="rating-text" className="block text-ui text-cream/80 mb-1.5">Anything we could do better? (optional)</label>
          <textarea id="rating-text" rows={3} maxLength={4000} value={text} onChange={e => setText(e.target.value)}
            className="w-full bg-ink border border-white/15 focus:border-white/40 outline-none px-3 py-2 text-body text-cream" />
        </div>
      )}
      {error && <p className="mt-3 text-ui text-rose-300" role="alert">{error}</p>}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
        <p className="text-caption text-cream/60 max-w-xs">This goes to the people who run the interview system. It is kept apart from your application, and the people deciding on it don’t see it.</p>
        <button type="submit" disabled={!rating || state === 'sending'} className="h-10 px-4 bg-cream text-ink text-ui font-medium hover:bg-white transition-colors disabled:cursor-not-allowed disabled:bg-white/20 disabled:text-cream/60">
          {state === 'sending' ? 'Sending' : 'Send'}
        </button>
      </div>
    </form>
  );
}
