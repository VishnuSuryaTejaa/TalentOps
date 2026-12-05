import React, { Suspense, lazy, useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, Eye, GitCompare, Loader2, XCircle } from 'lucide-react';
import { clock, featureVerdict, moments } from './replay';
import AssistantLog from './AssistantLog';

/* The candidate's workspace for observers (build item 16): their code as it is now, read-only, updated
   every couple of seconds while they code, and afterwards (while the interviewer asks about it) their
   final code. Follows the file they have open unless the observer picks another. Beside it: the test
   runs, the AI assistant conversation and what else they did, newest first. The mirror itself comes
   from live.js (useLiveWorkspace). */

const LiveEditor = lazy(() => import('./LiveEditor'));
const TEXT = { good: 'text-emerald-300', bad: 'text-rose-300', warn: 'text-amber-200', info: 'text-sky-200', muted: 'text-cream/50', ai: 'text-signal-100' };
const SHOWN = 40;

function span(msValue) {
  const s = Math.max(0, Math.round(msValue / 1000));
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)} min` : `${Math.floor(s / 3600)} h`;
}

export default function LiveWorkspace({ mirror, error, fix, stage, stageLog, name, now, live, scope }) {
  const [pinned, setPinned] = useState(null);
  const [diff, setDiff] = useState(false);
  const events = mirror?.events;
  const marks = useMemo(() => (events ? moments({ events }, stageLog) : []), [events, stageLog]);

  if (!mirror) {
    return (
      <div className="shrink-0 min-h-[600px] xl:h-[calc(100vh-9rem)] flex items-center justify-center gap-2.5 px-6 text-center">
        {error
          ? <p className="text-[13px] text-rose-300">Couldn't open their workspace: {error.message}</p>
          : <p className="flex items-center gap-2.5 font-mono text-[10.5px] uppercase tracking-[0.14em] text-cream/45"><Loader2 size={14} className="animate-spin" /> Opening their workspace</p>}
      </div>
    );
  }

  const files = mirror.files || {};
  const has = (p) => p != null && files[p] !== undefined;
  const paths = Object.keys(files).sort();
  const path = [pinned, mirror.active, ...mirror.changed, 'README.md'].find(has) || paths[0];
  const tabs = [...new Set([mirror.active, ...mirror.changed, pinned, path].filter(has))];
  const following = !pinned || pinned === mirror.active;
  const isNew = path != null && mirror.start[path] === undefined;         // created by the candidate: nothing to compare
  const t0 = Date.parse(stage?.started_at || '') || events[0]?.at_ms || 0;
  const serverNow = now + (mirror.skew || 0);
  const run = mirror.lastRun;
  const exchanges = mirror.exchanges || [];

  return (
    <div className="shrink-0 min-h-[600px] xl:h-[calc(100vh-9rem)] flex flex-col">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 px-6 sm:px-10 py-2.5 border-b border-white/[0.07] text-[12.5px]">
        <span className="text-cream/85">{live ? `${name} is coding` : `${name}'s final code`}</span>
        <span className="text-cream/45">{mirror.lastEdit ? `last edit ${span(serverNow - mirror.lastEdit)} ago` : 'no edits yet'} · changed {mirror.changed.length ? mirror.changed.join(', ') : 'nothing yet'}</span>
        {live && mirror.away && (
          <span className="inline-flex items-center gap-1.5 text-amber-200">
            <AlertTriangle size={12} /> {mirror.away.what === 'tab' ? 'Away from the coding tab' : 'Another window in front'} for {span(serverNow - mirror.away.since)}
          </span>
        )}
        <span className="ml-auto text-[11.5px] text-cream/35">
          {error ? 'Connection problem, retrying' : live ? `Updated ${span(now - mirror.polledAt)} ago` : 'The coding stage has ended'}
        </span>
      </div>

      <div className="flex-1 min-h-0 grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_320px]">
        <section className="min-w-0 min-h-[440px] flex flex-col">
          <div className="flex items-center gap-2 px-3 h-10 border-b border-white/[0.07] text-[12px]">
            <div className="flex items-center gap-0.5 min-w-0 overflow-x-auto">
              {tabs.map(p => (
                <button key={p} type="button" title={p} onClick={() => setPinned(p === mirror.active ? null : p)}
                  className={`shrink-0 inline-flex items-center gap-1.5 h-7 px-2 ${p === path ? 'bg-white/[0.08] text-cream' : 'text-cream/55 hover:text-cream'}`}>
                  {p.split('/').pop()}
                  {mirror.start[p] !== files[p] && <span className="w-1.5 h-1.5 rounded-full bg-brand-400" title="Changed by the candidate" />}
                  {p === mirror.active && <Eye size={11} className="text-cream/45" aria-label="Open in the candidate's editor" />}
                </button>
              ))}
            </div>
            <select value="" onChange={e => { if (e.target.value) setPinned(e.target.value); }} aria-label="Show another file"
              className="shrink-0 h-7 max-w-[130px] bg-ink border border-white/10 px-1.5 text-[11.5px] text-cream/60">
              <option value="">All files ({paths.length})</option>
              {paths.map(p => <option key={p} value={p}>{p}</option>)}
            </select>
            <span className="ml-auto" />
            {following
              ? <span className="shrink-0 text-cream/35">Following {name}</span>
              : <button type="button" onClick={() => setPinned(null)} className="shrink-0 text-cream/60 hover:text-cream underline underline-offset-4">Follow {name}</button>}
            <button type="button" onClick={() => setDiff(d => !d)} disabled={isNew} title={isNew ? 'A new file: nothing to compare' : undefined}
              className={`shrink-0 inline-flex items-center gap-1.5 h-7 px-2 disabled:opacity-40 ${diff && !isNew ? 'bg-white/15 text-cream' : 'text-cream/55 hover:text-cream'}`}>
              <GitCompare size={12} /> Changes since the start
            </button>
          </div>
          <div className="px-4 h-7 flex items-center gap-2 border-b border-white/[0.05] font-mono text-[10.5px] text-cream/40">
            <span className="truncate">{path}</span>
            {isNew && <span className="uppercase tracking-[0.12em] text-brand-300">New file</span>}
          </div>
          <div className="flex-1 min-h-[360px]">
            {path ? (
              <Suspense fallback={<div className="h-full flex items-center justify-center"><Loader2 size={16} className="animate-spin text-cream/40" /></div>}>
                <LiveEditor scope={scope} path={path} value={files[path]} original={mirror.start[path]} diff={diff && !isNew}
                  follow={following} at={mirror.at[path]} />
              </Suspense>
            ) : <p className="p-6 text-[13px] text-cream/40">No files.</p>}
          </div>
          <div className="px-4 py-2 border-t border-white/[0.07] text-[12px] min-h-[36px] flex items-center gap-2">
            {!run ? <span className="text-cream/40">No test run yet.</span>
              : run.type === 'tests'
                ? <>{run.failed ? <XCircle size={13} className="text-rose-300" /> : <CheckCircle2 size={13} className="text-emerald-300" />}
                  <span className="text-cream/75">Last test run ({clock(run.at_ms - t0)}): {run.passed} of {run.total} passed{run.failing?.length ? ` · failing: ${run.failing.join(', ')}` : ''}</span></>
                : run.feature != null
                  ? <>{run.accepted ? <CheckCircle2 size={13} className="text-emerald-300" /> : <XCircle size={13} className="text-amber-200" />}
                    <span className="text-cream/75">Last submission ({clock(run.at_ms - t0)}): the feature, {featureVerdict(run)}</span></>
                  : <>{run.fixed ? <CheckCircle2 size={13} className="text-emerald-300" /> : <XCircle size={13} className="text-amber-200" />}
                    <span className="text-cream/75">Last submission ({clock(run.at_ms - t0)}): ticket {run.ticket} {run.fixed ? 'fixed' : 'not fixed yet'}</span></>}
          </div>
        </section>

        <aside className="min-h-0 max-h-[640px] xl:max-h-none overflow-y-auto border-t xl:border-t-0 xl:border-l border-white/[0.07]">
          {fix?.assistant && (
            <AssistantLog assistant={{ ...fix.assistant, exchanges }} events={events} t0={t0} expand={exchanges[exchanges.length - 1]?.label} />
          )}
          <p className="px-4 h-9 flex items-center font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40 border-y border-white/[0.07]">What they did · newest first</p>
          <ol className="py-1">
            {marks.length === 0 && <li className="px-4 py-2 text-[12px] text-cream/40">Nothing yet.</li>}
            {marks.slice(-SHOWN).reverse().map((m, i) => (
              <li key={`${m.at}-${i}`} className="px-4 py-1.5 text-[12px] flex gap-2">
                <span className="font-mono tabular-nums text-cream/40 w-10 shrink-0">{clock(m.at - t0)}</span>
                <span className={TEXT[m.tone]}>{m.label}</span>
              </li>
            ))}
          </ol>
          {mirror.truncated && <p className="px-4 py-2 text-[11.5px] text-amber-200">A very long session: some changes may be missing from this view.</p>}
        </aside>
      </div>
    </div>
  );
}
