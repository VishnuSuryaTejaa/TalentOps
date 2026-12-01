import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Eye, Clock, PhoneOff, Send, Loader2, XCircle, ArrowLeft, ArrowRight, CornerDownRight, Undo2, Lock, MessageSquarePlus } from 'lucide-react';
import { BrandMark } from './visuals';
import { api, ApiError } from '../lib/api';

/*
 * Observer console for recruiters and hiring managers.
 *
 * Signed-in staff who open an interview link land here instead of the candidate lobby:
 * they never start the interview. They watch the live transcript and can leave notes for the
 * AI interviewer ("go deeper on X", "ask about Y"); the interviewer follows pending notes in
 * its next question and each note shows which question used it. The candidate never sees them.
 *
 * Polls GET /api/rooms/:id/monitor (every few seconds while live), POST/DELETE notes,
 * POST /api/rooms/:id/end to stop the interview.
 */

const SUGGESTIONS = [
  'Go deeper on their last answer',
  'Ask for a concrete example with numbers',
  'Move on to a new topic',
  'Ask a system design question',
  'Ask about working in a team',
  'Make the next question simpler',
];

const ROLE_LABEL = { recruiter: 'Recruiter', hiring_manager: 'Hiring manager', admin: 'Admin' };
const ENDED = ['COMPLETED', 'EVALUATION_COMPLETE', 'EVALUATION_FAILED', 'USER_ENDED', 'CANCELLED', 'MISSED'];

function clock(totalSeconds) {
  const s = Math.max(0, Math.floor(totalSeconds || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, '0');
  if (h >= 24) return `${Math.floor(h / 24)}d ${h % 24}h`;
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}

function when(iso) {
  if (!iso) return '';
  return new Date(iso).toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function ago(iso, now) {
  if (!iso) return '';
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 10) return 'just now';
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  return new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
}

const END_REASON = {
  completed: 'All questions were asked',
  candidate_ended: 'The candidate ended the interview',
  no_response: 'The candidate stopped responding',
  time_up: 'Time ran out',
  abandoned: 'The candidate left and didn\'t come back',
  consent_denied: 'The candidate declined consent',
  recruiter_ended: 'Ended by the hiring team',
};

export default function InterviewMonitor({ roomId }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);       // { status, message }
  const [me, setMe] = useState(null);
  const [now, setNow] = useState(Date.now());
  const [fetchedAt, setFetchedAt] = useState(Date.now());
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [flash, setFlash] = useState(null);       // { tone, text }
  const [ending, setEnding] = useState(false);
  const scrollRef = useRef(null);
  const stickRef = useRef(true);

  const load = useCallback(async () => {
    try {
      const d = await api(`/api/rooms/${roomId}/monitor`);
      setData(d); setFetchedAt(Date.now()); setError(null);
    } catch (e) {
      setError({ status: e instanceof ApiError ? e.status : 0, message: e.message });
    }
  }, [roomId]);

  useEffect(() => { load(); api('/api/auth/me').then(r => setMe(r.user)).catch(() => {}); }, [load]);
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);

  const status = data?.status;
  const live = status === 'ACTIVE';
  const ended = ENDED.includes(status);
  const evalDone = ['complete', 'skipped_no_answers', 'failed'].includes(data?.evaluation_status);

  // Poll fast while live, slower while waiting, and stop once the evaluation has settled.
  useEffect(() => {
    if (error?.status === 401 || error?.status === 403 || error?.status === 404) return undefined;
    if (ended && evalDone) return undefined;
    const ms = live ? 2500 : ended ? 8000 : 5000;
    const t = setInterval(() => { if (document.visibilityState === 'visible') load(); }, ms);
    return () => clearInterval(t);
  }, [live, ended, evalDone, error, load]);

  useEffect(() => { document.title = data ? `Observing · ${data.candidate_name} · TalentOps` : 'Observing · TalentOps'; }, [data]);

  const transcript = data?.session?.transcript || [];
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stickRef.current) el.scrollTop = el.scrollHeight;
  }, [transcript.length, data?.session?.thinking]);
  const onScroll = () => {
    const el = scrollRef.current;
    if (el) stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  const notes = data?.notes || [];
  const notesByTurn = useMemo(() => {
    const m = {};
    notes.filter(n => n.status === 'applied').forEach(n => { (m[n.applied_turn] = m[n.applied_turn] || []).push(n); });
    return m;
  }, [notes]);
  const pending = notes.filter(n => n.status === 'pending');

  const sendNote = async (e) => {
    e?.preventDefault();
    const text = draft.trim();
    if (!text || sending) return;
    setSending(true); setFlash(null);
    try {
      await api(`/api/rooms/${roomId}/notes`, { method: 'POST', body: { text } });
      setDraft('');
      setFlash({ tone: 'ok', text: live ? 'Sent. The interviewer will use it in the next question.' : 'Saved. The interviewer will use it in the first question.' });
      load();
    } catch (err) {
      setFlash({ tone: 'error', text: err.message });
    } finally { setSending(false); }
  };

  const withdraw = async (id) => {
    try { await api(`/api/rooms/${roomId}/notes/${id}`, { method: 'DELETE' }); load(); }
    catch (err) { setFlash({ tone: 'error', text: err.message }); load(); }
  };

  const endInterview = async () => {
    if (!window.confirm(`End the interview with ${data?.candidate_name}? The answers so far will be evaluated.`)) return;
    setEnding(true);
    try {
      const who = me?.role === 'hiring_manager' ? 'hiring_manager' : 'recruiter';
      await api(`/api/rooms/${roomId}/end?ended_by=${who}`, { method: 'POST' });
      await load();
    } catch (err) { setFlash({ tone: 'error', text: err.message }); } finally { setEnding(false); }
  };

  const remaining = data?.session?.remaining_seconds != null ? data.session.remaining_seconds - (now - fetchedAt) / 1000 : null;
  const q = data?.session?.turn || 0;
  const maxQ = data?.session?.max_questions || 0;
  const reviewHref = me?.role === 'recruiter' ? '/recruiter/interviews' : `/manager/review/${roomId}`;
  const homeHref = me?.role === 'recruiter' ? '/recruiter' : me?.role === 'admin' ? '/admin' : '/manager';

  /* ── access problems ─────────────────────────────────────────────────── */
  if (error && !data) {
    const signIn = error.status === 401;
    return (
      <Shell roomId={roomId}>
        <div className="m-auto max-w-md w-full px-6 text-center animate-fade-up">
          {signIn ? <Lock size={34} strokeWidth={1.5} className="mx-auto text-signal-300" /> : <XCircle size={34} strokeWidth={1.5} className="mx-auto text-rose-400" />}
          <p className="mt-6 font-mono text-[10.5px] uppercase tracking-[0.14em] text-cream/40">{signIn ? 'Observer access' : 'Room unavailable'}</p>
          <h1 className="display text-[34px] mt-3">{signIn ? 'Sign in to observe this interview.' : error.status === 404 ? 'This interview link is not valid.' : "We can't open this room."}</h1>
          <p className="mt-4 text-[14px] text-cream/60">{signIn ? 'Your staff session has expired.' : error.message}</p>
          <div className="mt-8 flex flex-col gap-3">
            {signIn && <a href={`/login?next=${encodeURIComponent(`/interview/${roomId}`)}`} className="cta"><span className="flex-1">Sign in</span><span><ArrowRight size={16} /></span></a>}
            {(signIn || error.status === 403) && <a href={`/interview/${roomId}?as=candidate`} className="text-[13px] text-cream/50 hover:text-cream underline underline-offset-4">I'm the candidate</a>}
          </div>
        </div>
      </Shell>
    );
  }

  if (!data) {
    return (
      <Shell roomId={roomId}>
        <div className="m-auto flex items-center gap-3"><Loader2 size={16} className="animate-spin text-cream/50" /><span className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-cream/50">Opening observer view</span></div>
      </Shell>
    );
  }

  const opensAt = data.join_window?.opens_at ? new Date(data.join_window.opens_at).getTime() : null;

  return (
    <Shell roomId={roomId} title={data.role_title} right={
      <div className="flex items-center gap-3 sm:gap-5">
        <StatusPill status={status} thinking={data.session.thinking} />
        {live && maxQ > 0 && (
          <div className="hidden md:flex items-center gap-3">
            <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-cream/45">Q {String(Math.max(q, 1)).padStart(2, '0')} / {String(maxQ).padStart(2, '0')}</span>
            <span className="flex gap-1">{Array.from({ length: maxQ }, (_, i) => <span key={i} className={`h-1 w-4 ${i < q ? 'bg-brand-500' : 'bg-white/12'}`} />)}</span>
          </div>
        )}
        {live && remaining != null && <span className="font-mono text-[12px] tabular-nums text-cream/80 flex items-center gap-1.5"><Clock size={12} className="text-cream/40" />{clock(remaining)}</span>}
        {(live || status === 'WAITING') && (
          <button type="button" onClick={endInterview} disabled={ending} className="h-8 px-3 inline-flex items-center gap-1.5 border border-rose-400/40 text-rose-300 hover:bg-rose-500 hover:text-white hover:border-rose-500 font-mono text-[10.5px] uppercase tracking-[0.12em] transition-colors disabled:opacity-40">
            {ending ? <Loader2 size={13} className="animate-spin" /> : <PhoneOff size={13} />} End
          </button>
        )}
      </div>
    }>
      <div className="relative z-10 flex items-center gap-2.5 px-4 sm:px-8 py-2.5 border-b border-white/[0.07] bg-signal-500/[0.06] text-[12.5px] text-cream/70">
        <Eye size={14} className="text-signal-300 shrink-0" />
        <span className="flex-1">You're observing{me ? ` as ${me.name} (${ROLE_LABEL[me.role] || me.role})` : ''}. The candidate can't see or hear you, and never sees your notes.</span>
        <a href={homeHref} className="hidden sm:inline-flex items-center gap-1 font-mono text-[10px] uppercase tracking-[0.12em] text-cream/50 hover:text-cream"><ArrowLeft size={12} /> Dashboard</a>
      </div>

      <div className="relative z-10 flex-1 grid lg:grid-cols-[1fr_400px] min-h-0 lg:max-h-[calc(100vh-6.5rem)]">
        {/* ── left: what's happening ─────────────────────────────────────── */}
        <section className="flex flex-col min-h-0">
          <div className="px-6 sm:px-10 pt-8 pb-5 border-b border-white/[0.07]">
            <p className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-signal-300">Observer / {data.role_title}</p>
            <h1 className="display text-[30px] sm:text-[40px] mt-3">{data.candidate_name}</h1>
            <dl className="mt-5 grid grid-cols-2 sm:grid-cols-4 gap-y-3 border-t border-white/[0.08] pt-4">
              {[
                ['Scheduled', when(data.slot_iso) || 'Any time'],
                ['Length', `${data.duration_minutes} min`],
                ['Answered', `${data.session.answered} of ${maxQ}`],
                ['Last activity', live ? ago(data.session.last_activity, now) : ended ? 'Ended' : 'Not started'],
              ].map(([k, v]) => (
                <div key={k} className="pr-3">
                  <dt className="font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40">{k}</dt>
                  <dd className="mt-1 text-[13px] text-cream/85">{v}</dd>
                </div>
              ))}
            </dl>
          </div>

          {!live && !ended && (
            <div className="m-auto max-w-lg w-full px-6 py-12 text-center animate-fade-up">
              <span className="relative inline-flex w-3 h-3"><span className="absolute inset-0 rounded-full bg-signal-400 animate-ping opacity-60" /><span className="relative w-3 h-3 rounded-full bg-signal-400" /></span>
              <p className="mt-6 font-mono text-[10.5px] uppercase tracking-[0.14em] text-cream/45">{status === 'CANCELLED' ? 'Cancelled' : 'Waiting for the candidate'}</p>
              <h2 className="display text-[28px] mt-3">{data.join_window?.can_join ? `The room is open. ${data.candidate_name.split(' ')[0]} hasn't joined yet.` : opensAt && opensAt > now ? `The room opens in ${clock((opensAt - now) / 1000)}.` : 'The room is closed.'}</h2>
              <p className="mt-4 text-[14px] leading-relaxed text-cream/55">This page updates on its own. Want the interviewer to start somewhere specific? Leave a note now and it shapes the very first question.</p>
              <a href={`/interview/${roomId}?as=candidate`} target="_blank" rel="noreferrer" className="mt-6 inline-flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.12em] text-cream/40 hover:text-cream">Open the candidate's view (for testing) <ArrowRight size={12} /></a>
            </div>
          )}

          {(live || (ended && transcript.length > 0)) && (
            <ol ref={scrollRef} onScroll={onScroll} className="flex-1 overflow-y-auto px-6 sm:px-10 py-6 space-y-6 min-h-[320px]" aria-live="polite">
              {transcript.map((t, i) => {
                const firstOfTurn = t.speaker === 'interviewer' && transcript.findIndex(x => x.speaker === 'interviewer' && x.turn === t.turn) === i;
                const used = firstOfTurn ? notesByTurn[t.turn] || [] : [];
                return (
                  <li key={i} className="animate-fade-in max-w-[820px]">
                    <p className={`font-mono text-[9.5px] uppercase tracking-[0.14em] ${t.speaker === 'candidate' ? 'text-brand-400' : 'text-signal-300'}`}>
                      {t.speaker === 'candidate' ? `${data.candidate_name.split(' ')[0]} · answer ${t.turn}` : firstOfTurn ? `Interviewer · question ${t.turn}` : 'Interviewer'}
                    </p>
                    <p className={`mt-1.5 text-[15px] leading-relaxed ${t.speaker === 'candidate' ? 'text-cream/75 pl-4 border-l border-brand-500/40' : 'text-cream'}`}>{t.text}</p>
                    {used.map(n => (
                      <p key={n.id} className="mt-2 inline-flex items-start gap-1.5 text-[12px] text-signal-300/90 bg-signal-500/[0.08] border border-signal-400/20 px-2.5 py-1.5">
                        <CornerDownRight size={12} className="mt-[2px] shrink-0" /> Followed {n.author_name}'s note: “{n.text}”
                      </p>
                    ))}
                  </li>
                );
              })}
              {live && (
                <li className="flex items-center gap-2.5 font-mono text-[10.5px] uppercase tracking-[0.14em] text-cream/45">
                  {data.session.thinking
                    ? <><Loader2 size={13} className="animate-spin text-signal-300" /> Interviewer is preparing question {q + 1}{pending.length ? ` · using ${pending.length} note${pending.length > 1 ? 's' : ''}` : ''}</>
                    : <><span className="flex gap-1">{[0, 1, 2].map(k => <span key={k} className="w-1.5 h-1.5 bg-brand-400 animate-blink" style={{ animationDelay: `${k * 0.2}s` }} />)}</span> Waiting for {data.candidate_name.split(' ')[0]}'s answer to question {q}</>}
                </li>
              )}
            </ol>
          )}

          {ended && (
            <div className="px-6 sm:px-10 py-6 border-t border-white/[0.07] flex flex-wrap items-center gap-x-8 gap-y-3">
              <div>
                <p className="font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40">Interview ended</p>
                <p className="mt-1 text-[14px] text-cream/85">{status === 'CANCELLED' ? 'Cancelled by the hiring team' : END_REASON[data.end_reason] || (data.ended_by && data.ended_by !== 'candidate' && data.ended_by !== 'system' ? `Ended by the ${ROLE_LABEL[data.ended_by]?.toLowerCase() || data.ended_by}` : 'Finished')}</p>
              </div>
              <div>
                <p className="font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40">AI assessment</p>
                <p className="mt-1 text-[14px] text-cream/85 flex items-center gap-2">
                  {data.evaluation_status === 'complete' ? 'Ready' : data.evaluation_status === 'skipped_no_answers' ? 'No answers to assess' : data.evaluation_status === 'failed' ? 'Failed. It retries when opened' : <><Loader2 size={13} className="animate-spin" /> Evaluating</>}
                </p>
              </div>
              {status !== 'CANCELLED' && <a href={reviewHref} className="cta ml-auto"><span className="flex-1">{me?.role === 'recruiter' ? 'Back to interviews' : 'Open the review'}</span><span><ArrowRight size={16} /></span></a>}
            </div>
          )}
        </section>

        {/* ── right: notes to the interviewer ───────────────────────────── */}
        <aside className="flex flex-col min-h-0 border-t lg:border-t-0 lg:border-l border-white/[0.07] bg-ink-2/40">
          <div className="flex items-center justify-between px-6 h-12 border-b border-white/[0.07] font-mono text-[10px] uppercase tracking-[0.14em] text-cream/45">
            <span className="flex items-center gap-2"><MessageSquarePlus size={13} /> Guide the interviewer</span>
            <span>{pending.length} waiting</span>
          </div>

          {!ended ? (
            <form onSubmit={sendNote} className="px-6 pt-5 pb-4 border-b border-white/[0.07]">
              <label htmlFor="note" className="sr-only">Note for the interviewer</label>
              <textarea id="note" rows={3} maxLength={500} value={draft} onChange={e => setDraft(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) sendNote(e); }}
                placeholder={live ? 'e.g. Ask how they tested the caching change' : 'e.g. Start with their Kafka project'}
                className="w-full resize-none bg-ink border border-white/15 focus:border-signal-400/60 px-3 py-2.5 text-[13.5px] text-cream placeholder:text-cream/30 focus:outline-none" />
              <div className="mt-2 flex flex-wrap gap-1.5">
                {SUGGESTIONS.map(s => (
                  <button key={s} type="button" onClick={() => setDraft(s)} className="px-2 py-1 border border-white/10 hover:border-white/30 text-[11.5px] text-cream/60 hover:text-cream transition-colors">{s}</button>
                ))}
              </div>
              <div className="mt-3 flex items-center gap-3">
                <button type="submit" disabled={!draft.trim() || sending} className="h-10 px-4 bg-signal-500 hover:bg-signal-600 text-white font-mono text-[10.5px] uppercase tracking-[0.12em] disabled:opacity-35 inline-flex items-center gap-1.5">
                  {sending ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />} Send note
                </button>
                <span className="text-[11.5px] text-cream/40">{live ? 'Used in the next question' : 'Used in the first question'}</span>
              </div>
              {flash && <p className={`mt-3 text-[12.5px] ${flash.tone === 'error' ? 'text-rose-300' : 'text-emerald-300'}`}>{flash.text}</p>}
            </form>
          ) : (
            <p className="px-6 py-4 border-b border-white/[0.07] text-[12.5px] text-cream/50">The interview has ended. Notes are kept here for the record.</p>
          )}

          <ol className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
            {notes.length === 0 && <li className="text-[12.5px] text-cream/40">No notes yet. Notes steer what the interviewer asks next; it phrases them naturally in its own words.</li>}
            {[...notes].reverse().map(n => (
              <li key={n.id} className="border border-white/[0.08] px-3.5 py-3">
                <p className="text-[13px] leading-relaxed text-cream/85">{n.text}</p>
                <div className="mt-2 flex items-center gap-2 font-mono text-[9.5px] uppercase tracking-[0.12em]">
                  {n.status === 'applied'
                    ? <span className="text-emerald-400">Used in Q{n.applied_turn}</span>
                    : ended ? <span className="text-cream/35">Not used</span>
                    : <span className="text-amber-300">Waiting</span>}
                  <span className="text-cream/35 normal-case tracking-normal font-sans text-[11.5px]">· {n.author_name} · {ago(n.created_at, now)}</span>
                  {n.status === 'pending' && !ended && (
                    <button type="button" onClick={() => withdraw(n.id)} className="ml-auto inline-flex items-center gap-1 text-cream/45 hover:text-rose-300"><Undo2 size={11} /> Withdraw</button>
                  )}
                </div>
              </li>
            ))}
          </ol>
        </aside>
      </div>
    </Shell>
  );
}

function Shell({ roomId, title, right, children }) {
  return (
    <div className="relative min-h-screen bg-ink text-cream flex flex-col overflow-hidden grain">
      <div className="absolute inset-0 bg-grid-ink pointer-events-none" />
      <header className="relative z-10 flex items-center justify-between gap-3 px-4 sm:px-8 h-16 border-b border-white/[0.07]">
        <div className="flex items-center gap-3 min-w-0">
          <BrandMark size={26} />
          <span className="font-display text-[15px] font-medium">TalentOps</span>
          <span className="hidden sm:inline font-mono text-[10px] uppercase tracking-[0.14em] text-cream/40 truncate">/ Observer{title ? ` / ${title}` : ''}</span>
        </div>
        {right || <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-cream/35">Room · {roomId.slice(0, 8)}</span>}
      </header>
      <main className="relative z-10 flex-1 flex flex-col min-h-0">{children}</main>
    </div>
  );
}

function StatusPill({ status, thinking }) {
  const map = {
    ACTIVE: { label: thinking ? 'Live · thinking' : 'Live', dot: 'bg-rose-500', text: 'text-rose-300', ping: true },
    SCHEDULED: { label: 'Not started', dot: 'bg-cream/40', text: 'text-cream/55' },
    WAITING: { label: 'Waiting', dot: 'bg-amber-400', text: 'text-amber-300' },
    CANCELLED: { label: 'Cancelled', dot: 'bg-cream/30', text: 'text-cream/45' },
  };
  const s = map[status] || { label: 'Ended', dot: 'bg-emerald-400', text: 'text-emerald-300' };
  return (
    <span className={`inline-flex items-center gap-2 font-mono text-[10px] uppercase tracking-[0.14em] ${s.text}`}>
      <span className="relative inline-flex w-2 h-2">
        {s.ping && <span className={`absolute inset-0 rounded-full ${s.dot} animate-ping opacity-70`} />}
        <span className={`relative w-2 h-2 rounded-full ${s.dot}`} />
      </span>
      {s.label}
    </span>
  );
}
