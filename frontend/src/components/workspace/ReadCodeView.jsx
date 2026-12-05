import React, { Suspense, lazy, useMemo, useState } from 'react';
import { BookOpen, FileCode2, FileText, Loader2, Eye } from 'lucide-react';

/* The Read stage (docs/INTERVIEW_V2_PLAN.md §4): the task's code, read-only, beside the interviewer's
   question and the candidate's answer controls (`children`). There's no AI and nothing to change: the
   candidate looks around and talks it through. The editor's models live under "read/", apart from the
   coding workspace's own, so the files the candidate edits later start from the workspace's copy. */

const CodeEditor = lazy(() => import('./CodeEditor'));

function firstFile(paths) {
  return paths.find(p => p === 'README.md') || paths.find(p => p.endsWith('api.py')) || paths.find(p => p.endsWith('.py')) || paths[0] || null;
}

export default function ReadCodeView({ read, children }) {
  const files = useMemo(() => read?.files || {}, [read]);
  const paths = useMemo(() => Object.keys(files).sort((a, b) => {
    const da = a.includes('/'), db = b.includes('/');
    return da === db ? a.localeCompare(b) : da ? 1 : -1;            // top-level files first
  }), [files]);
  const [picked, setPicked] = useState(null);
  const active = picked && files[picked] !== undefined ? picked : firstFile(paths);
  const groups = useMemo(() => {
    const out = {};
    for (const p of paths) (out[p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : ''] ||= []).push(p);
    return Object.entries(out).sort(([a], [b]) => a.localeCompare(b));
  }, [paths]);

  return (
    // On wide screens the three columns fill the window below the header and each scrolls on its own: the
    // grid grows to the window (flex-1, capped by max-h) and its one row is exactly that tall (an auto row
    // would grow with the transcript and push the page instead).
    <div className="flex-1 grid grid-cols-1 lg:grid-cols-[230px_1fr_400px] lg:grid-rows-[minmax(0,1fr)] min-h-0 lg:max-h-[calc(100vh-4rem)] bg-ink text-cream">
      <aside className="hidden lg:block min-h-0 overflow-y-auto border-r border-white/[0.07]" aria-label="Files">
        <div className="flex items-center gap-2 px-4 h-10 border-b border-white/[0.07] font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/45">
          <BookOpen size={12} className="text-signal-300 shrink-0" /> <span className="truncate">{read?.task?.title || 'The code'}</span>
        </div>
        <div className="px-2 py-2">
          {groups.map(([dir, list]) => (
            <div key={dir || '.'} className="mb-1">
              {dir && <p className="px-2 py-1 font-mono text-[10.5px] text-cream/40">{dir}/</p>}
              {list.map(p => {
                const Icon = p.endsWith('.py') ? FileCode2 : FileText;
                return (
                  <button key={p} type="button" onClick={() => setPicked(p)} title={p} aria-current={active === p ? 'true' : undefined}
                    className={`w-full flex items-center gap-1.5 rounded-[6px] ${dir ? 'pl-5' : 'pl-2'} pr-1 h-7 text-left text-[12.5px] ${active === p ? 'bg-white/[0.08] text-cream' : 'text-cream/65 hover:bg-white/[0.04] hover:text-cream'}`}>
                    <Icon size={13} className="shrink-0 text-cream/35" /><span className="truncate">{p.slice(dir ? dir.length + 1 : 0)}</span>
                  </button>
                );
              })}
            </div>
          ))}
        </div>
        {read?.task?.summary && <p className="px-4 py-3 border-t border-white/[0.07] text-[11.5px] leading-relaxed text-cream/40">{read.task.summary}</p>}
      </aside>

      <section className="min-w-0 min-h-0 flex flex-col">
        <div className="flex items-center gap-3 px-4 h-10 border-b border-white/[0.07] shrink-0">
          <label className="lg:hidden flex-1 min-w-0">
            <span className="sr-only">File</span>
            <select value={active || ''} onChange={e => setPicked(e.target.value)}
              className="w-full bg-ink-2 border border-white/10 rounded-[6px] h-7 px-2 font-mono text-[11.5px] text-cream">
              {paths.map(p => <option key={p} value={p}>{p}</option>)}
            </select>
          </label>
          <span className="hidden lg:inline font-mono text-[11.5px] text-cream/70 truncate">{active}</span>
          <span className="ml-auto inline-flex items-center gap-1.5 font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/35 shrink-0"><Eye size={12} /> Read only · no AI</span>
        </div>
        <div className="flex-1 min-h-[320px]">
          {active ? (
            <Suspense fallback={<div className="h-full flex items-center justify-center"><Loader2 size={16} className="animate-spin text-cream/40" /></div>}>
              <CodeEditor path={`read/${active}`} defaultValue={files[active] ?? ''} readOnly />
            </Suspense>
          ) : <div className="h-full flex items-center justify-center text-[13px] text-cream/35">There’s no code to show.</div>}
        </div>
      </section>

      <aside className="min-h-0 flex flex-col border-t lg:border-t-0 lg:border-l border-white/[0.07] bg-ink-2/40" aria-label="The interviewer">
        {children}
      </aside>
    </div>
  );
}
