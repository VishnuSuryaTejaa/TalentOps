import React, { useEffect, useRef } from 'react';
import { Sparkles } from 'lucide-react';
import RichReply from './RichReply';
import { lineSpan } from './assistantFacts';
import { clock } from './replay';

const PATCH_STATUS = { offered: 'not decided', applied: 'applied', dismissed: 'dismissed', stale: 'no longer matched the file' };

/* The candidate's exchanges with the AI assistant, with what it was shown and what they did with each
   suggestion, for the replay (click one to jump to it: `onJump`) and the observer's live view (`expand`:
   an exchange to keep open, such as the newest). `openRef`: an exchange a report linked to. */
export default function AssistantLog({ assistant, events, t0, onJump = null, openRef = null, expand = null }) {
  const linked = useRef(null);
  useEffect(() => { linked.current?.scrollIntoView({ block: 'center' }); }, []);
  if (!assistant || (assistant.mode === 'off' && !assistant.exchanges?.length)) return null;
  const atOf = (ex) => events.find(e => e.type === 'assistant' && e.ref === ex.label)?.at_ms ?? new Date(ex.at).getTime();
  const hyps = Object.entries(assistant.hypotheses || {}).flatMap(([n, list]) => list.map(h => ({ n, ...h })));
  // Fix, then Build: each stage has its own mode and budget.
  const mode = assistant.stages?.length > 1
    ? assistant.stages.map(s => `${s.stage === 'build' ? 'feature' : 'tickets'} ${s.mode}`).join(' → ')
    : assistant.mode;
  return (
    <>
      <p className="px-4 h-9 flex items-center gap-1.5 font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40 border-y border-white/[0.07]">
        <Sparkles size={10} className="text-signal-300" /> AI assistant · {mode}
        <span className="ml-auto normal-case tracking-normal font-sans text-[11.5px] tabular-nums">{assistant.used ?? assistant.exchanges?.length ?? 0} of {assistant.max_messages} messages</span>
      </p>
      <div className="px-4 py-2 space-y-3 text-[12px]">
        {hyps.map((h, i) => (
          <p key={`h${i}`} className="text-cream/70"><span className="font-mono text-cream/40 mr-1.5">T{h.n}</span>Hypothesis: “{h.text}”</p>
        ))}
        {!assistant.exchanges?.length && <p className="text-cream/40">{onJump ? "They didn't use the assistant." : "They haven't asked the assistant anything yet."}</p>}
        {(assistant.exchanges || []).map(ex => (
          <details key={ex.label} className={`group ${ex.label === openRef ? '-mx-2 px-2 py-1 rounded bg-signal-400/10 ring-1 ring-signal-300/40' : ''}`}
            open={ex.label === openRef || ex.label === expand || undefined} ref={ex.label === openRef ? linked : undefined}>
            <summary className="cursor-pointer list-none flex gap-2 text-cream/75 hover:text-cream">
              {onJump
                ? <button type="button" onClick={e => { e.preventDefault(); onJump(atOf(ex)); }} className="font-mono tabular-nums text-cream/40 hover:text-signal-100 w-10 shrink-0 text-left">{clock(atOf(ex) - t0)}</button>
                : <span className="font-mono tabular-nums text-cream/40 w-10 shrink-0">{clock(atOf(ex) - t0)}</span>}
              <span><span className="font-mono text-signal-100 mr-1">{ex.label}</span>{ex.message}</span>
            </summary>
            <div className="mt-1.5 ml-12 space-y-1.5 text-cream/60">
              <p className="text-[11px] text-cream/40">
                {ex.mode}{ex.stage === 'build' ? ' · the feature' : ex.ticket ? ` · ticket ${ex.ticket}` : ''} · saw {ex.context?.open || 'no open file'}
                {ex.context?.selection ? ` (${lineSpan(ex.context.selection)} selected)` : ''}
                {ex.context?.tests ? ` · last run ${ex.context.tests.passed} of ${ex.context.tests.total} passed` : ''}
                {ex.withheld ? (ex.stage === 'build' ? ' · held back until their plan' : ' · held back until a hypothesis') : ''}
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
