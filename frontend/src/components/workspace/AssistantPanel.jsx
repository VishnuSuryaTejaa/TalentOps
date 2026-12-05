import React, { useEffect, useRef, useState } from 'react';
import { Sparkles, Send, Loader2, Check, X, Lightbulb, PencilLine } from 'lucide-react';
import RichReply from './RichReply';
import { lineSpan } from './assistantFacts';

/* The restricted AI assistant in the coding workspace (app/workspace/assistant.py).
   The server checks every reply against the exercise's rules before it arrives, so replies come
   whole rather than streamed. A suggested change is applied by the workspace (onApply) into the
   editor, where the candidate can undo it like any edit. `client` is the workspace client;
   `onResponse` takes every { result, view } the server returns, so the budget stays current.
   In the Build stage (summary.kind "feature") it has a budget of its own, and its suggested changes
   wait for the candidate's plan, written in the workspace's feature card. */

const MODE = {
  explain: { label: 'Explain', rule: 'Explains code, errors and test output. It doesn’t write code.' },
  pair: { label: 'Pair', rule: 'Explains, and can suggest small changes to the open file. You review each one before it’s applied.' },
};

const STATUS = {
  applied: ['Applied', 'text-emerald-300'],
  dismissed: ['Dismissed', 'text-cream/40'],
  stale: ['Not applied: your file had changed', 'text-amber-300'],
};

/** The lines a change removes and adds, with a little context around them. */
function Diff({ find, replace }) {
  const a = find.split('\n');
  const b = replace.split('\n');
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
  let end = 0;
  while (end < a.length - start && end < b.length - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end += 1;
  const rows = [
    ...a.slice(Math.max(0, start - 2), start).map(t => [' ', t]),
    ...a.slice(start, a.length - end).map(t => ['-', t]),
    ...b.slice(start, b.length - end).map(t => ['+', t]),
    ...a.slice(a.length - end, a.length - end + 2).map(t => [' ', t]),
  ];
  return (
    <div className="font-mono text-[11px] leading-[1.65] overflow-x-auto">
      {rows.map(([sign, t], i) => (
        <div key={i} className={`whitespace-pre ${sign === '-' ? 'bg-rose-500/[0.12] text-rose-200' : sign === '+' ? 'bg-emerald-500/[0.12] text-emerald-200' : 'text-cream/40'}`}>
          <span className="inline-block w-5 text-center select-none opacity-60">{sign}</span>{t || ' '}
        </div>
      ))}
    </div>
  );
}

function Suggestion({ patch, busy, disabled, onApply, onDismiss }) {
  const [label, tone] = STATUS[patch.status] || [];
  return (
    <div className="mt-2.5 rounded-[8px] border border-white/[0.09] bg-black/25 overflow-hidden">
      <div className="flex items-center gap-1.5 px-3 h-8 border-b border-white/[0.06] font-mono text-[9.5px] uppercase tracking-[0.12em] text-cream/45">
        <PencilLine size={11} className="shrink-0" /> Suggested change
        <span className="normal-case tracking-normal font-sans text-[11.5px] text-cream/60 truncate">· {patch.path}</span>
      </div>
      <div className="py-1.5 max-h-60 overflow-y-auto"><Diff find={patch.find} replace={patch.replace} /></div>
      {patch.why && <p className="px-3 pb-2 text-[12px] leading-relaxed text-cream/60">{patch.why}</p>}
      <div className="flex items-center gap-2 px-3 py-2 border-t border-white/[0.06]">
        {patch.status === 'offered' ? (
          <>
            <button type="button" onClick={onApply} disabled={disabled || busy}
              className="h-7 px-2.5 inline-flex items-center gap-1.5 bg-emerald-500/90 hover:bg-emerald-400 text-ink font-mono text-[10px] uppercase tracking-[0.12em] disabled:opacity-40">
              {busy ? <Loader2 size={12} className="animate-spin" /> : <Check size={12} />} Apply
            </button>
            <button type="button" onClick={onDismiss} disabled={disabled || busy}
              className="h-7 px-2.5 inline-flex items-center gap-1.5 border border-white/15 hover:border-white/35 text-cream/70 font-mono text-[10px] uppercase tracking-[0.12em] disabled:opacity-40">
              <X size={12} /> Dismiss
            </button>
            <span className="ml-auto text-[11px] text-cream/35">Read it before applying.</span>
          </>
        ) : (
          <span className={`text-[12px] ${tone}`}>
            {label}{patch.status === 'applied' && patch.lines ? ` to ${lineSpan(patch.lines)}. Undo works as usual.` : ''}
          </span>
        )}
      </div>
    </div>
  );
}

function Hypothesis({ summary, client, onResponse, disabled }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  if (!summary.hypothesis_gate || !summary.ticket) return null;
  const current = summary.hypothesis;
  const save = async (e) => {
    e.preventDefault();
    setSaving(true); setError('');
    try {
      onResponse(await client.hypothesis(text));
      setEditing(false);
    } catch (err) { setError(err.message || String(err)); } finally { setSaving(false); }
  };
  return (
    <div className="px-4 py-3 border-b border-white/[0.07]">
      <p className="font-mono text-[9.5px] uppercase tracking-[0.12em] text-cream/40 flex items-center gap-1.5">
        <Lightbulb size={11} className={current ? 'text-signal-300' : 'text-amber-300'} /> Your hypothesis · ticket {summary.ticket}
      </p>
      {current && !editing ? (
        <div className="mt-1.5 flex items-start gap-2">
          <p className="flex-1 text-[12.5px] leading-relaxed text-cream/80 border-l-2 border-signal-300/40 pl-2.5">{current}</p>
          {!disabled && <button type="button" onClick={() => { setText(current); setEditing(true); }} className="font-mono text-[10px] uppercase tracking-[0.12em] text-cream/40 hover:text-cream">Revise</button>}
        </div>
      ) : (
        <form onSubmit={save} className="mt-1.5">
          <p className="text-[11.5px] leading-relaxed text-cream/45">
            What do you think is wrong, and where? {summary.mode === 'pair'
              ? 'Suggested changes unlock once you’ve written it.'
              : 'Until you write it, the assistant answers “where’s the bug?” with a question.'}
          </p>
          <textarea value={text} onChange={e => setText(e.target.value)} rows={2} maxLength={600} disabled={disabled || saving}
            placeholder="For example: the total is wrong because the discount is applied after tax"
            className="mt-2 w-full resize-none bg-black/30 border border-white/10 focus:border-signal-300/50 rounded-[6px] px-2.5 py-1.5 text-[12.5px] text-cream placeholder:text-cream/25 outline-none" />
          {error && <p className="mt-1 text-[11.5px] text-rose-300">{error}</p>}
          <div className="mt-1.5 flex items-center gap-2">
            <button type="submit" disabled={disabled || saving || text.trim().length < 15}
              className="h-7 px-2.5 inline-flex items-center gap-1.5 border border-signal-300/40 hover:border-signal-300/70 text-signal-100 font-mono text-[10px] uppercase tracking-[0.12em] disabled:opacity-40">
              {saving ? <Loader2 size={12} className="animate-spin" /> : <Check size={12} />} Save hypothesis
            </button>
            {editing && <button type="button" onClick={() => setEditing(false)} className="font-mono text-[10px] uppercase tracking-[0.12em] text-cream/40 hover:text-cream">Cancel</button>}
          </div>
        </form>
      )}
    </div>
  );
}

export default function AssistantPanel({ client, summary, disabled, getContext, onApply, onResponse, onClose, className = '' }) {
  const [exchanges, setExchanges] = useState([]);
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(null);       // the message on its way
  const [busyPatch, setBusyPatch] = useState(null);
  const [error, setError] = useState('');
  const scroller = useRef(null);

  useEffect(() => {
    let alive = true;
    client.assistant().then(res => {
      if (!alive) return;
      onResponse(res);
      setExchanges(res?.result?.exchanges || []);
    }).catch(err => alive && setError(err.message || String(err)));
    return () => { alive = false; };
  }, [client]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [exchanges.length, sending]);

  const mode = MODE[summary.mode] || MODE.explain;
  const left = summary.left ?? 0;
  const locked = summary.mode === 'pair' && !summary.changes_unlocked;
  const building = summary.kind === 'feature';

  const send = async (e) => {
    e?.preventDefault();
    const message = draft.trim();
    if (!message || sending || disabled || !left) return;
    setSending(message); setError('');
    try {
      const res = onResponse(await client.ask({ message, ...getContext() }));
      const ex = res?.result?.exchange;
      if (ex) { setExchanges(list => [...list, ex]); setDraft(''); }
    } catch (err) { setError(err.message || String(err)); } finally { setSending(null); }
  };

  const decide = async (ex, index, how) => {
    setBusyPatch(`${ex.label}:${index}`); setError('');
    try {
      const res = how === 'apply' ? await onApply(ex, index) : onResponse(await client.decide(ex.label, index, 'dismissed'));
      const updated = res?.result?.exchange;
      if (updated) setExchanges(list => list.map(e => (e.label === updated.label ? updated : e)));
    } catch (err) { setError(err.message || String(err)); } finally { setBusyPatch(null); }
  };

  return (
    <aside className={`min-h-0 flex flex-col bg-ink-2 border-l border-white/[0.07] ${className}`} aria-label="AI assistant">
      <div className="flex items-center gap-2 px-4 h-9 border-b border-white/[0.07] font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/45 shrink-0">
        <Sparkles size={11} className="text-signal-300" /> AI assistant · {mode.label}
        <span className={`ml-auto normal-case tracking-normal font-sans text-[12px] tabular-nums ${left <= 3 ? 'text-amber-300' : 'text-cream/55'}`} title={building ? 'Messages left for the feature' : 'Messages left in this exercise'}>
          {left} of {summary.max_messages} left
        </span>
        {onClose && <button type="button" onClick={onClose} aria-label="Hide the assistant" className="text-cream/40 hover:text-cream"><X size={13} /></button>}
      </div>
      <p className="px-4 py-2 text-[11.5px] leading-relaxed text-cream/45 border-b border-white/[0.05] shrink-0">
        {mode.rule}{locked ? (building ? ' Suggested changes unlock once you save your plan, on the left.'
          : ' Suggested changes unlock once you write your hypothesis.') : ''}
      </p>
      <Hypothesis key={summary.ticket} summary={summary} client={client} onResponse={onResponse} disabled={disabled} />

      <div ref={scroller} className="flex-1 min-h-0 overflow-y-auto px-4 py-3 space-y-5" aria-live="polite">
        {!exchanges.length && !sending && (
          <div className="text-[12px] leading-relaxed text-cream/40 space-y-2 pt-1">
            <p>Ask about what the code does, what a failing test means, or how a library works.</p>
            <p>{building
              ? 'The assistant sees the feature’s ticket, your plan, the file list, your open file and selection, and your last test run. It can be wrong.'
              : 'The assistant sees the ticket, the file list, your open file and selection, and your last test run. It doesn’t know where the bugs are, and it can be wrong.'}</p>
          </div>
        )}
        {exchanges.map((ex, i) => (
          <div key={ex.label}>
            {ex.stage === 'build' && i > 0 && exchanges[i - 1].stage !== 'build' && (
              <p className="mb-4 flex items-center gap-2 font-mono text-[9.5px] uppercase tracking-[0.12em] text-cream/35">
                <span className="h-px flex-1 bg-white/[0.08]" /> The feature <span className="h-px flex-1 bg-white/[0.08]" />
              </p>
            )}
            <div className="flex justify-end">
              <p className="max-w-[90%] rounded-[10px] rounded-br-[3px] bg-brand-500/[0.14] border border-brand-400/20 px-3 py-2 text-[12.5px] leading-relaxed text-cream/90 whitespace-pre-wrap">{ex.message}</p>
            </div>
            <div className="mt-2 text-[12.5px] leading-relaxed text-cream/80 space-y-1">
              <p className="font-mono text-[9.5px] uppercase tracking-[0.12em] text-cream/35 flex items-center gap-1.5">
                <Sparkles size={10} /> {ex.label}{ex.withheld ? (ex.stage === 'build' ? ' · held back until your plan' : ' · held back until your hypothesis') : ''}
              </p>
              <RichReply text={ex.reply || ''} />
              {(ex.patches || []).map((p, i) => (
                <Suggestion key={i} patch={p} disabled={disabled} busy={busyPatch === `${ex.label}:${i}`}
                  onApply={() => decide(ex, i, 'apply')} onDismiss={() => decide(ex, i, 'dismiss')} />
              ))}
            </div>
          </div>
        ))}
        {sending && (
          <div>
            <div className="flex justify-end">
              <p className="max-w-[90%] rounded-[10px] rounded-br-[3px] bg-brand-500/[0.08] border border-brand-400/15 px-3 py-2 text-[12.5px] text-cream/60 whitespace-pre-wrap">{sending}</p>
            </div>
            <p className="mt-2 inline-flex items-center gap-2 text-[12px] text-cream/45"><Loader2 size={12} className="animate-spin" /> Thinking…</p>
          </div>
        )}
      </div>

      <form onSubmit={send} className="border-t border-white/[0.07] p-3 shrink-0">
        {error && <p role="alert" className="mb-2 text-[12px] leading-snug text-rose-300">{error}</p>}
        <textarea value={draft} onChange={e => setDraft(e.target.value)} rows={3} maxLength={1500}
          disabled={disabled || !left}
          onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }}
          placeholder={left ? 'Ask about the code, an error or a test…' : 'You’ve used all your messages to the assistant.'}
          className="w-full resize-none bg-black/30 border border-white/10 focus:border-brand-400/60 rounded-[8px] px-3 py-2 text-[12.5px] text-cream placeholder:text-cream/30 outline-none disabled:opacity-50" />
        <div className="mt-2 flex items-center gap-3">
          <p className="flex-1 text-[11px] leading-snug text-cream/35">Sends your open file, selection and last test run. Your conversation is part of the interview record.</p>
          <button type="submit" disabled={disabled || !!sending || !left || !draft.trim()}
            className="h-8 px-3 inline-flex items-center gap-1.5 bg-brand-500 hover:bg-brand-400 text-white font-mono text-[10.5px] uppercase tracking-[0.12em] disabled:opacity-40">
            {sending ? <Loader2 size={12} className="animate-spin" /> : <Send size={12} />} Ask
          </button>
        </div>
      </form>
    </aside>
  );
}
