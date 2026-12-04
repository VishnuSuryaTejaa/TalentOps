import React, { Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react';
import { Play, Pause, ShieldCheck, ShieldAlert, FileCode2, FileText, GitCompare, Eye, CheckCircle2, XCircle, Loader2, Sparkles } from 'lucide-react';
import { moments, prepare, stateAt } from './replay';
import RichReply from './RichReply';
import { lineSpan } from './assistantFacts';

/* Replay of a coding stage: scrub or play through it, see the files exactly as they were at any
   moment (or their changes since the start), and jump to test runs, submissions, pastes, tab
   switches and the AI assistant's exchanges. The server has already checked the replay against
   every saved version. A report links to a moment (`focus`: a time, a file and line of the final
   code, or an exchange with the assistant; see components/report/links.js). */

const ReplayEditor = lazy(() => import('./ReplayEditor'));
const SPEEDS = [1, 4, 16, 64];
const TONE = { good: 'bg-emerald-400', bad: 'bg-rose-400', warn: 'bg-amber-300', info: 'bg-sky-300', muted: 'bg-cream/40', ai: 'bg-signal-400' };
const TEXT = { good: 'text-emerald-300', bad: 'text-rose-300', warn: 'text-amber-200', info: 'text-sky-200', muted: 'text-cream/50', ai: 'text-signal-100' };
const PATCH_STATUS = { offered: 'not decided', applied: 'applied', dismissed: 'dismissed', stale: 'no longer matched the file' };
const SNAP_MS = 5000;          // a linked time this close to a marked moment opens at that moment

/* Where a report's link opens the replay: an exchange's own moment, else the linked time (on the
   nearest marked moment, so that moment's run or change is already in view), else, for a file of the
   final code, the end. */
function openingTime(model, marks, focus) {
  if (!focus) return model.t0;
  let at = focus.at;
  if (focus.ref) at = model.events.find(e => e.type === 'assistant' && e.ref === focus.ref)?.at_ms ?? at;
  if (at == null) return focus.file ? model.t1 : model.t0;
  const near = marks.reduce((best, m) => (Math.abs(m.at - at) <= SNAP_MS && (!best || Math.abs(m.at - at) < Math.abs(best.at - at)) ? m : best), null);
  return Math.min(model.t1, Math.max(model.t0, near && near.at >= at ? near.at : at));
}

/* The candidate's exchanges with the AI assistant, with what it was shown and what they did with
   each suggestion. Click one to jump to it. */
function AssistantLog({ assistant, events, t0, onJump, openRef }) {
  const linked = useRef(null);
  useEffect(() => { linked.current?.scrollIntoView({ block: 'center' }); }, []);
  if (!assistant || (assistant.mode === 'off' && !assistant.exchanges?.length)) return null;
  const atOf = (ex) => events.find(e => e.type === 'assistant' && e.ref === ex.label)?.at_ms ?? new Date(ex.at).getTime();
  const hyps = Object.entries(assistant.hypotheses || {}).flatMap(([n, list]) => list.map(h => ({ n, ...h })));
  return (
    <>
      <p className="px-4 h-9 flex items-center gap-1.5 font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40 border-y border-white/[0.07]">
        <Sparkles size={10} className="text-signal-300" /> AI assistant · {assistant.mode}
        <span className="ml-auto normal-case tracking-normal font-sans text-[11.5px] tabular-nums">{assistant.used ?? assistant.exchanges?.length ?? 0} of {assistant.max_messages} messages</span>
      </p>
      <div className="px-4 py-2 space-y-3 text-[12px]">
        {hyps.map((h, i) => (
          <p key={`h${i}`} className="text-cream/70"><span className="font-mono text-cream/40 mr-1.5">T{h.n}</span>Hypothesis: “{h.text}”</p>
        ))}
        {!assistant.exchanges?.length && <p className="text-cream/40">They didn't use the assistant.</p>}
        {(assistant.exchanges || []).map(ex => (
          <details key={ex.label} className={`group ${ex.label === openRef ? '-mx-2 px-2 py-1 rounded bg-signal-400/10 ring-1 ring-signal-300/40' : ''}`}
            open={ex.label === openRef || undefined} ref={ex.label === openRef ? linked : undefined}>
            <summary className="cursor-pointer list-none flex gap-2 text-cream/75 hover:text-cream">
              <button type="button" onClick={e => { e.preventDefault(); onJump(atOf(ex)); }} className="font-mono tabular-nums text-cream/40 hover:text-signal-100 w-10 shrink-0 text-left">{clock(atOf(ex) - t0)}</button>
              <span><span className="font-mono text-signal-100 mr-1">{ex.label}</span>{ex.message}</span>
            </summary>
            <div className="mt-1.5 ml-12 space-y-1.5 text-cream/60">
              <p className="text-[11px] text-cream/40">
                {ex.mode}{ex.ticket ? ` · ticket ${ex.ticket}` : ''} · saw {ex.context?.open || 'no open file'}
                {ex.context?.selection ? ` (${lineSpan(ex.context.selection)} selected)` : ''}
                {ex.context?.tests ? ` · last run ${ex.context.tests.passed} of ${ex.context.tests.total} passed` : ''}
                {ex.withheld ? ' · held back until a hypothesis' : ''}
              </p>
              <div className="space-y-1"><RichReply text={ex.reply || ''} /></div>
              {(ex.patches || []).map((p, i) => (
                <p key={i} className="text-[11.5px]"><span className="text-signal-100">Suggested change to {p.path}:</span> {PATCH_STATUS[p.status] || p.status}{p.lines ? ` (${lineSpan(p.lines)})` : ''}. {p.why}</p>
              ))}
              {(ex.dropped || []).length > 0 && <p className="text-[11px] text-amber-200/80">Blocked by the rules: {ex.dropped.map(d => d.reason).join(', ')}.</p>}
              {ex.code_removed > 0 && <p className="text-[11px] text-amber-200/80">Code removed from the reply by the rules: {ex.code_removed}.</p>}
            </div>
          </details>
        ))}
      </div>
    </>
  );
}

function clock(msValue) {
  const s = Math.max(0, Math.floor(msValue / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

function Verified({ check, truncated }) {
  if (truncated) return <span className="inline-flex items-center gap-1.5 text-amber-200"><ShieldAlert size={14} /> Very long session: the replay may stop early</span>;
  if (!check?.saves_checked) return <span className="inline-flex items-center gap-1.5 text-cream/50"><ShieldAlert size={14} /> No editor saves to check this replay against</span>;
  if (check.faithful) return <span className="inline-flex items-center gap-1.5 text-emerald-300" title="Every version the candidate saved was rebuilt from the recorded edits and matched the saved file"><ShieldCheck size={14} /> {check.saves_checked === 1 ? 'Verified against the 1 save' : `Verified against all ${check.saves_checked} saves`}</span>;
  return <span className="inline-flex items-center gap-1.5 text-amber-200" title="Some edits weren't recorded (for example the connection dropped), so parts of the replay are approximate"><ShieldAlert size={14} /> {check.matched} of {check.saves_checked} saves match: some edits are missing</span>;
}

export default function ReplayView({ data, focus = null }) {
  const model = useMemo(() => prepare(data), [data]);
  const marks = useMemo(() => moments(model, data.stage?.log || []), [model, data]);
  const [opened] = useState(() => openingTime(model, marks, focus));
  const [t, setT] = useState(opened);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(16);
  const [pinned, setPinned] = useState(focus?.file || null);
  const [diff, setDiff] = useState(Boolean(focus?.diff));
  const state = useMemo(() => stateAt(model, t), [model, t]);
  // The moment a timed link points at (a link to a line of the final code has no moment of its own).
  const linkedAt = focus && !focus.ref && focus.at != null ? opened : null;
  const linkedMark = useRef(null);
  useEffect(() => { linkedMark.current?.scrollIntoView({ block: 'center' }); }, []);

  useEffect(() => {
    if (!playing) return undefined;
    const id = setInterval(() => setT(x => {
      const next = x + 250 * speed;
      if (next >= model.t1) { setPlaying(false); return model.t1; }
      return next;
    }), 250);
    return () => clearInterval(id);
  }, [playing, speed, model.t1]);

  const paths = Object.keys(state.files).sort();
  const has = (p) => p != null && state.files[p] !== undefined;
  // A pinned file, else the candidate's open file; before they opened one, the first file they saw,
  // and with no record of that, the first file they changed.
  const path = [pinned, state.active, model.firstOpen, ...model.changed, 'README.md'].find(has) || paths[0];
  const isNew = path != null && model.start[path] === undefined;     // created by the candidate: nothing to compare
  const span = model.t1 - model.t0;
  const pos = (at) => `${Math.min(100, Math.max(0, ((at - model.t0) / span) * 100))}%`;
  const run = state.lastRun;

  return (
    <div className="flex-1 min-h-0 flex flex-col bg-ink text-cream">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2 border-b border-white/[0.07] text-[12.5px]">
        <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-signal-300">Replay</span>
        <span className="text-cream/80">{data.task?.title}</span>
        <Verified check={data.verified} truncated={data.truncated} />
        {model.snapshots && <span className="text-cream/45">No editor events: showing the code saved at each test run</span>}
      </div>

      <div className="px-4 pt-3 pb-2 border-b border-white/[0.07]">
        <div className="flex items-center gap-3">
          <button type="button" onClick={() => { if (t >= model.t1) setT(model.t0); setPlaying(p => !p); }} aria-label={playing ? 'Pause' : 'Play'}
            className="w-8 h-8 inline-flex items-center justify-center rounded-full bg-brand-500 hover:bg-brand-400 text-white">
            {playing ? <Pause size={14} /> : <Play size={14} />}
          </button>
          <span className="font-mono text-[12px] tabular-nums text-cream/80 w-[92px]">{clock(t - model.t0)} / {clock(span)}</span>
          <div className="relative flex-1 h-8">
            {marks.map((m, i) => (
              <button key={i} type="button" title={`${clock(m.at - model.t0)} · ${m.label}`} onClick={() => { setPlaying(false); setT(m.at); }}
                className={`absolute top-0 w-1.5 h-3 -ml-[3px] rounded-sm ${TONE[m.tone]}`} style={{ left: pos(m.at) }} />
            ))}
            <input type="range" min={model.t0} max={model.t1} step={250} value={t} aria-label="Replay position"
              onChange={e => { setPlaying(false); setT(Number(e.target.value)); }}
              className="absolute left-0 right-0 bottom-0 w-full accent-[#e8643a]" />
          </div>
          <div className="flex items-center gap-1 font-mono text-[10.5px]">
            {SPEEDS.map(s => (
              <button key={s} type="button" onClick={() => setSpeed(s)}
                className={`h-6 px-1.5 rounded ${speed === s ? 'bg-white/15 text-cream' : 'text-cream/45 hover:text-cream'}`}>{s}×</button>
            ))}
          </div>
        </div>
      </div>

      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-[240px_1fr_300px]">
        <aside className="min-h-0 overflow-y-auto border-r border-white/[0.07] py-2">
          <p className="px-4 h-7 flex items-center font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40">Files at this moment</p>
          {paths.map(p => {
            const changed = model.start[p] !== state.files[p];
            const Icon = p.endsWith('.py') ? FileCode2 : FileText;
            return (
              <button key={p} type="button" onClick={() => setPinned(p === pinned ? null : p)}
                className={`w-full flex items-center gap-1.5 px-4 h-7 text-[12px] text-left ${p === path ? 'bg-white/[0.08] text-cream' : 'text-cream/60 hover:text-cream'}`}>
                <Icon size={12} className="shrink-0 text-cream/35" />
                <span className="truncate flex-1">{p}</span>
                {changed && <span className="w-1.5 h-1.5 rounded-full bg-brand-400" title="Changed by the candidate" />}
                {p === state.active && <Eye size={11} className="text-cream/40" title="Open in the candidate's editor" />}
              </button>
            );
          })}
          <p className="px-4 pt-4 text-[11.5px] leading-relaxed text-cream/40">
            The view follows the file the candidate had open. Pick a file to stay on it.
          </p>
        </aside>

        <section className="min-w-0 min-h-0 flex flex-col">
          <div className="flex items-center gap-3 px-4 h-9 border-b border-white/[0.07] text-[12px]">
            <span className="text-cream/80 truncate">{path}</span>
            {isNew && <span className="font-mono text-[9.5px] uppercase tracking-[0.12em] text-brand-300">New file</span>}
            {pinned &&<button type="button" onClick={() => setPinned(null)} className="text-cream/45 hover:text-cream">Follow the candidate</button>}
            <button type="button" onClick={() => setDiff(d => !d)}
              className={`ml-auto inline-flex items-center gap-1.5 h-6 px-2 rounded ${diff ? 'bg-white/15 text-cream' : 'text-cream/55 hover:text-cream'}`}>
              <GitCompare size={12} /> Changes since the start
            </button>
          </div>
          <div className="flex-1 min-h-[260px]">
            {path ? (
              <Suspense fallback={<div className="h-full flex items-center justify-center"><Loader2 size={16} className="animate-spin text-cream/40" /></div>}>
                <ReplayEditor path={path} value={state.files[path]} original={model.start[path]} diff={diff && !isNew}
                  line={focus?.file === path ? focus.line : null} />
              </Suspense>
            ) : <p className="p-6 text-cream/40 text-[13px]">No files.</p>}
          </div>
          <div className="px-4 py-2 border-t border-white/[0.07] text-[12px] min-h-[36px] flex items-center gap-2">
            {!run ? <span className="text-cream/40">No test run yet at this point.</span>
              : run.type === 'tests'
                ? <>{run.failed ? <XCircle size={13} className="text-rose-300" /> : <CheckCircle2 size={13} className="text-emerald-300" />}
                  <span className="text-cream/75">Last test run ({clock(run.at_ms - model.t0)}): {run.passed} of {run.total} passed{run.failing?.length ? ` · failing: ${run.failing.join(', ')}` : ''}</span></>
                : <>{run.fixed ? <CheckCircle2 size={13} className="text-emerald-300" /> : <XCircle size={13} className="text-amber-200" />}
                  <span className="text-cream/75">Last submission ({clock(run.at_ms - model.t0)}): ticket {run.ticket} {run.fixed ? 'fixed' : 'not fixed yet'}</span></>}
          </div>
        </section>

        <aside className="min-h-0 overflow-y-auto border-l border-white/[0.07]">
          <p className="px-4 h-9 flex items-center font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40 border-b border-white/[0.07]">Tickets</p>
          <ol className="px-4 py-2 space-y-1.5 text-[12px]">
            {(data.tickets || []).map(tk => (
              <li key={tk.n} className="text-cream/70">
                <span className="font-mono text-cream/40 mr-1.5">T{tk.n}</span>{tk.ticket_title}
                <span className="block text-cream/40">Bug: {tk.bug_title} · {tk.status === 'done' ? 'fixed' : tk.status.replace(/_/g, ' ')}</span>
              </li>
            ))}
          </ol>
          <AssistantLog assistant={data.assistant} events={model.events} t0={model.t0} openRef={focus?.ref}
            onJump={at => { setPlaying(false); setT(at); }} />
          <p className="px-4 h-9 flex items-center font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40 border-y border-white/[0.07]">Moments</p>
          <ol className="py-1">
            {marks.length === 0 && <li className="px-4 py-2 text-[12px] text-cream/40">Nothing recorded.</li>}
            {marks.map((m, i) => (
              <li key={i} ref={m.at === linkedAt ? linkedMark : undefined}>
                <button type="button" onClick={() => { setPlaying(false); setT(m.at); }}
                  className={`w-full text-left px-4 py-1.5 text-[12px] flex gap-2 hover:bg-white/[0.04] ${m.at <= t ? '' : 'opacity-50'} ${m.at === linkedAt ? 'bg-white/[0.06] shadow-[inset_2px_0_0_#e8643a]' : ''}`}>
                  <span className="font-mono tabular-nums text-cream/40 w-10 shrink-0">{clock(m.at - model.t0)}</span>
                  <span className={TEXT[m.tone]}>{m.label}</span>
                </button>
              </li>
            ))}
          </ol>
        </aside>
      </div>
    </div>
  );
}
