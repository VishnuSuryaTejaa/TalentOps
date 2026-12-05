import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Play, Send, Flag, FilePlus2, Trash2, Loader2, CheckCircle2, XCircle, Lock, Clock, FileCode2, FileText, X, ChevronDown, ChevronRight, CircleDot, SkipForward, Sparkles, Hammer, ClipboardList } from 'lucide-react';

/* The candidate's coding workspace for the coding stages (also used by staff practice runs): Fix, a
   ladder of bug tickets, then Build, a small feature with a plan written first, in the same files.
   `client` talks to the server: view, files, read, save, remove, tests, submit, done, plan; every call
   returns { result, view, stage_ended }. Files autosave every few seconds and before tests or a
   submission; a file changed elsewhere is reloaded, never overwritten. The AI assistant, when the
   exercise has one, sits on the right (AssistantPanel). `onStage` hears the coding stage's type
   whenever it changes (Fix to Build). */

import { useRecorder } from './recorder';
import { exampleTestPath, firstFile, isCodeFile, isTestFile } from './files';
import AssistantPanel from './AssistantPanel';

const CodeEditor = lazy(() => import('./CodeEditor'));
const AUTOSAVE_MS = 3000;
const VIEW_REFRESH_MS = 15000;
const WIDE = '(min-width: 1280px)';           // wide enough for the assistant as a third column

const modelIs = (model, path) => model && (model.uri.path === `/${path}` || model.uri.path === path);

function clock(seconds) {
  if (seconds == null) return '--:--';
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

const TICKET_STATE = {
  done: ['Fixed', 'text-emerald-300', CheckCircle2],
  timed_out: ['Time box ended', 'text-amber-300', SkipForward],
  skipped: ['Not finished', 'text-cream/45', SkipForward],
  not_reached: ['Not reached', 'text-cream/30', Lock],
  locked: ['Opens after the one before', 'text-cream/35', Lock],
};

const FEATURE_STATE = {
  done: ['Accepted', 'text-emerald-300', CheckCircle2],
  timed_out: ['Time ran out', 'text-amber-300', SkipForward],
  skipped: ['Not finished', 'text-cream/45', SkipForward],
};
const PLAN_MIN = 15;                          // the server's shortest plan (app/workspace/controller.py)
const PLAN_MAX = 800;

function Section({ title, action, children }) {
  return (
    <div className="border-b border-white/[0.07]">
      <div className="flex items-center justify-between px-4 h-9 font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40">
        <span>{title}</span>{action}
      </div>
      <div className="pb-3">{children}</div>
    </div>
  );
}

function Tickets({ tickets }) {
  return (
    <ol className="px-3 space-y-1.5">
      {tickets.map(t => {
        if (t.status === 'active') {
          return (
            <li key={t.n} className="rounded-[8px] border border-brand-500/40 bg-brand-500/[0.07] px-3 py-2.5">
              <p className="font-mono text-[9.5px] uppercase tracking-[0.12em] text-brand-300 flex items-center gap-1.5"><CircleDot size={11} /> Ticket {t.n} · open</p>
              <p className="mt-1.5 text-[13px] font-medium text-cream leading-snug">{t.title}</p>
              <p className="mt-1.5 text-[12.5px] leading-relaxed text-cream/70">{t.body}</p>
            </li>
          );
        }
        const [label, tone, Icon] = TICKET_STATE[t.status] || TICKET_STATE.locked;
        return (
          <li key={t.n} className="px-3 py-2 rounded-[8px] border border-white/[0.06]">
            <p className={`font-mono text-[9.5px] uppercase tracking-[0.12em] flex items-center gap-1.5 ${tone}`}><Icon size={11} /> Ticket {t.n} · {label}</p>
            {t.title && <p className="mt-1 text-[12.5px] text-cream/55 leading-snug">{t.title}</p>}
          </li>
        );
      })}
    </ol>
  );
}

function Feature({ feature }) {
  if (feature.status === 'active') {
    return (
      <div className="mx-3 rounded-[8px] border border-brand-500/40 bg-brand-500/[0.07] px-3 py-2.5">
        <p className="font-mono text-[9.5px] uppercase tracking-[0.12em] text-brand-300 flex items-center gap-1.5"><Hammer size={11} /> Feature · open</p>
        <p className="mt-1.5 text-[13px] font-medium text-cream leading-snug">{feature.title}</p>
        <p className="mt-1.5 text-[12.5px] leading-relaxed text-cream/70 whitespace-pre-line">{feature.body}</p>
      </div>
    );
  }
  const [label, tone, Icon] = FEATURE_STATE[feature.status] || TICKET_STATE.locked;
  return (
    <div className="mx-3 px-3 py-2 rounded-[8px] border border-white/[0.06]">
      <p className={`font-mono text-[9.5px] uppercase tracking-[0.12em] flex items-center gap-1.5 ${tone}`}><Icon size={11} /> Feature · {label}</p>
      <p className="mt-1 text-[12.5px] text-cream/55 leading-snug">{feature.title}</p>
    </div>
  );
}

/** The candidate's plan for the feature: written before they build it, revisable, every version kept.
    `gate`: the assistant's suggested changes wait for it. */
function Plan({ feature, client, onResponse, disabled, gate, inputRef }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const current = feature.plan;
  const save = async (e) => {
    e.preventDefault();
    setSaving(true); setError('');
    try {
      onResponse(await client.plan(text));
      setEditing(false);
    } catch (err) { setError(err.message || String(err)); } finally { setSaving(false); }
  };
  return (
    <div className="mx-3 mt-2 rounded-[8px] border border-white/[0.08] px-3 py-2.5">
      <p className="font-mono text-[9.5px] uppercase tracking-[0.12em] text-cream/40 flex items-center gap-1.5">
        <ClipboardList size={11} className={current ? 'text-signal-300' : 'text-amber-300'} /> Your plan{feature.plans > 1 ? ` · version ${feature.plans}` : ''}
      </p>
      {current && !editing ? (
        <div className="mt-1.5 flex items-start gap-2">
          <p className="flex-1 text-[12.5px] leading-relaxed text-cream/80 border-l-2 border-signal-300/40 pl-2.5 whitespace-pre-line">{current}</p>
          {!disabled && <button type="button" onClick={() => { setText(current); setEditing(true); }} className="font-mono text-[10px] uppercase tracking-[0.12em] text-cream/40 hover:text-cream">Revise</button>}
        </div>
      ) : disabled ? (
        <p className="mt-1.5 text-[12px] text-cream/40">No plan written.</p>
      ) : (
        <form onSubmit={save} className="mt-1.5">
          <p className="text-[11.5px] leading-relaxed text-cream/45">
            Before you start: a few lines on what you’ll change, where, and how you’ll test it. You can revise it as you go.
            {gate ? ' The assistant’s suggested changes unlock once it’s saved.' : ''}
          </p>
          <textarea ref={inputRef} value={text} onChange={e => setText(e.target.value)} rows={4} maxLength={PLAN_MAX} disabled={saving}
            placeholder={'1. Add …\n2. Change …\n3. Test …'} aria-label="Your plan for the feature"
            className="mt-2 w-full resize-y bg-black/30 border border-white/10 focus:border-signal-300/50 rounded-[6px] px-2.5 py-1.5 text-[12.5px] leading-relaxed text-cream placeholder:text-cream/25 outline-none" />
          {error && <p className="mt-1 text-[11.5px] text-rose-300">{error}</p>}
          <div className="mt-1.5 flex items-center gap-2">
            <button type="submit" disabled={saving || text.trim().length < PLAN_MIN}
              className="h-7 px-2.5 inline-flex items-center gap-1.5 border border-signal-300/40 hover:border-signal-300/70 text-signal-100 font-mono text-[10px] uppercase tracking-[0.12em] disabled:opacity-40">
              {saving ? <Loader2 size={12} className="animate-spin" /> : <CheckCircle2 size={12} />} Save plan
            </button>
            {editing && <button type="button" onClick={() => setEditing(false)} className="font-mono text-[10px] uppercase tracking-[0.12em] text-cream/40 hover:text-cream">Cancel</button>}
            <span className="ml-auto text-[11px] tabular-nums text-cream/30">{text.length}/{PLAN_MAX}</span>
          </div>
        </form>
      )}
    </div>
  );
}

function FileTree({ files, active, dirty, onOpen, onDelete, disabled }) {
  const groups = useMemo(() => {
    const out = {};
    for (const f of files) {
      const dir = f.path.includes('/') ? f.path.slice(0, f.path.lastIndexOf('/')) : '';
      (out[dir] ||= []).push(f);
    }
    return Object.entries(out).sort(([a], [b]) => a.localeCompare(b));
  }, [files]);
  return (
    <div className="px-2">
      {groups.map(([dir, list]) => (
        <div key={dir || '.'} className="mb-1">
          {dir && <p className="px-2 py-1 font-mono text-[10.5px] text-cream/40">{dir}/</p>}
          {list.map(f => {
            const name = f.path.slice(dir ? dir.length + 1 : 0);
            const Icon = isCodeFile(f.path) ? FileCode2 : FileText;
            return (
              <div key={f.path} className={`group flex items-center gap-1.5 rounded-[6px] ${dir ? 'pl-5' : 'pl-2'} pr-1 h-7 text-[12.5px] cursor-pointer ${active === f.path ? 'bg-white/[0.08] text-cream' : 'text-cream/65 hover:bg-white/[0.04] hover:text-cream'}`}
                onClick={() => f.editable && onOpen(f.path)} title={f.editable ? f.path : `${f.path} (too large or not text)`}>
                <Icon size={13} className="shrink-0 text-cream/35" />
                <span className="truncate flex-1">{name}</span>
                {(dirty[f.path] || f.changed) && <span className={`w-1.5 h-1.5 rounded-full ${dirty[f.path] ? 'bg-signal-300' : 'bg-brand-400'}`} title={dirty[f.path] ? 'Saving…' : 'Changed by you'} />}
                {!disabled && <button type="button" aria-label={`Delete ${f.path}`} onClick={e => { e.stopPropagation(); onDelete(f.path); }}
                  className="opacity-0 group-hover:opacity-100 p-0.5 text-cream/35 hover:text-rose-300"><Trash2 size={12} /></button>}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

function TestsPanel({ tests, running }) {
  const [open, setOpen] = useState(false);
  const failing = (tests?.tests || []).filter(t => !t.passed && !t.skipped);
  const passing = (tests?.tests || []).filter(t => t.passed);
  return (
    <div className="h-[220px] shrink-0 border-t border-white/[0.07] flex flex-col min-h-0">
      <div className="flex items-center gap-3 px-4 h-9 border-b border-white/[0.05] font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40">
        <span>Tests</span>
        {running && <span className="inline-flex items-center gap-1.5 normal-case tracking-normal font-sans text-[12px] text-cream/60"><Loader2 size={12} className="animate-spin" /> Running…</span>}
        {!running && tests && (
          <span className="normal-case tracking-normal font-sans text-[12px] flex items-center gap-3">
            {tests.timed_out ? <span className="text-amber-300">Timed out</span> : <>
              <span className={failing.length ? 'text-rose-300' : 'text-emerald-300'}>{failing.length ? `${failing.length} failed` : 'All passed'}</span>
              <span className="text-cream/45">{tests.passed} of {tests.total} passed · {(tests.duration_ms / 1000).toFixed(1)}s</span>
            </>}
          </span>
        )}
        {tests?.output && <button type="button" onClick={() => setOpen(o => !o)} className="ml-auto inline-flex items-center gap-1 hover:text-cream">{open ? <ChevronDown size={12} /> : <ChevronRight size={12} />} Output</button>}
      </div>
      <div className="flex-1 overflow-y-auto px-4 py-2 font-mono text-[12px]">
        {!tests && !running && <p className="text-cream/35 font-sans text-[12.5px] pt-2">Run the tests to see which pass. Your editor saves on its own; Run tests always uses your latest code.</p>}
        {open && tests?.output && <pre className="whitespace-pre-wrap text-cream/60 text-[11.5px] mb-3">{tests.output}</pre>}
        {failing.map(t => (
          <div key={t.module + t.name} className="py-1">
            <p className="flex items-center gap-2 text-rose-300"><XCircle size={13} className="shrink-0" /> {t.name}</p>
            {t.message && <p className="pl-[21px] text-cream/55 text-[11.5px] whitespace-pre-wrap break-words">{t.message}</p>}
          </div>
        ))}
        {passing.map(t => <p key={t.module + t.name} className="py-0.5 flex items-center gap-2 text-cream/50"><CheckCircle2 size={13} className="text-emerald-400/80 shrink-0" /> {t.name}</p>)}
      </div>
    </div>
  );
}

export default function WorkspaceView({ client, onEnded, onStage, endedLabel = 'The coding exercise has ended.', endedActions = null, endedDetails = null, readOnly = false }) {
  const [view, setView] = useState(null);
  const [files, setFiles] = useState([]);
  const [tabs, setTabs] = useState([]);
  const [active, setActive] = useState(null);
  const [dirty, setDirty] = useState({});
  const [tests, setTests] = useState(null);
  const [busy, setBusy] = useState(null);
  const [notice, setNotice] = useState(null);
  const [remaining, setRemaining] = useState(null);
  const [ended, setEnded] = useState(false);
  const [opened, setOpened] = useState({});      // path -> text when opened (the editor's starting value)
  const docs = useRef({});                    // path -> { text, saved, hash, version }
  // Record only once the server has said the stage is live (a page reopened after the end records nothing).
  const { record } = useRecorder(client.events, { recording: view !== null && !readOnly && !ended });
  const endedRef = useRef(false);
  const editorRef = useRef(null);
  const fromAssistant = useRef(false);        // the edit being made is a suggested change the candidate applied
  const [showAssistant, setShowAssistant] = useState(() => !!window.matchMedia?.(WIDE).matches);
  const planRef = useRef(null);
  const [buildBanner, setBuildBanner] = useState(false);     // Build has just started after Fix
  const stageType = view?.stage?.type;
  const lastStage = useRef(null);
  useEffect(() => {
    if (!stageType) return;
    if (lastStage.current === 'fix' && stageType === 'build') setBuildBanner(true);
    if (lastStage.current !== stageType) onStage?.(stageType);
    lastStage.current = stageType;
  }, [stageType]); // eslint-disable-line react-hooks/exhaustive-deps

  const apply = useCallback((res) => {
    if (res?.view) {
      setView(res.view);
      setRemaining(res.view.stage?.active ? res.view.stage.remaining_s : 0);
    }
    if (res?.stage_ended && !endedRef.current) {
      endedRef.current = true;
      setEnded(true);
      onEnded?.(res.view);
    }
    return res;
  }, [onEnded]);

  const fail = useCallback((err) => setNotice({ tone: 'error', text: err?.message || String(err) }), []);

  const refreshFiles = useCallback(async () => {
    const res = apply(await client.files());
    if (res?.result?.files) setFiles(res.result.files);
  }, [client, apply]);

  const openFile = useCallback(async (path) => {
    if (!docs.current[path]) {
      const res = apply(await client.read(path));
      if (!res?.result) return;
      docs.current[path] = { text: res.result.content, saved: res.result.content, hash: res.result.hash };
      setOpened(o => ({ ...o, [path]: res.result.content }));
    }
    setTabs(t => (t.includes(path) ? t : [...t, path]));
    setActive(path);
  }, [client, apply]);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const first = apply(await client.view());
        if (!alive || first?.stage_ended) return;
        const res = apply(await client.files());
        const list = res?.result?.files || [];
        if (!alive) return;
        setFiles(list);
        const start = firstFile(list.filter(f => f.editable !== false).map(f => f.path));
        if (start) await openFile(start);
      } catch (err) { if (alive) fail(err); }
    })();
    return () => { alive = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Save every file that changed since it was last saved. Passes run strictly one after another
  // (a queue), so two saves of the same file never race and a failed pass never blocks later ones.
  const savePass = useCallback(async () => {
    let savedAny = false;
    for (const [path, d] of Object.entries(docs.current)) {
      if (d.text === d.saved) continue;
      const text = d.text;
      const version = d.version;
      try {
        const res = apply(await client.save(path, text, d.hash));
        if (res?.result?.hash) {
          d.saved = text; d.hash = res.result.hash; savedAny = true;
          record({ type: 'saved', path, hash: res.result.hash, ...(version ? { v: version } : {}) });
        }
      } catch (err) {
        if (err?.status !== 409 || !/changed somewhere else/.test(err.message)) throw err;
        const fresh = apply(await client.read(path));
        if (fresh?.result) {
          Object.assign(d, { text: fresh.result.content, saved: fresh.result.content, hash: fresh.result.hash });
          (await import('./monaco')).setModelText(path, fresh.result.content);
          setNotice({ tone: 'warning', text: `${path} was changed in another window, so it was reloaded.` });
        }
      }
    }
    setDirty(Object.fromEntries(Object.entries(docs.current).filter(([, d]) => d.text !== d.saved).map(([p]) => [p, true])));
    if (savedAny) refreshFiles().catch(() => {});        // shows which files the candidate has changed
  }, [client, apply, refreshFiles, record]);
  const saveQueue = useRef(Promise.resolve());
  const saveAll = useCallback(() => {
    const next = saveQueue.current.then(savePass, savePass);
    saveQueue.current = next.catch(() => {});
    return next;
  }, [savePass]);

  useEffect(() => {
    if (readOnly) return undefined;
    const t = setInterval(() => { if (!endedRef.current) saveAll().catch(fail); }, AUTOSAVE_MS);
    return () => clearInterval(t);
  }, [saveAll, fail, readOnly]);

  useEffect(() => {
    const t = setInterval(() => setRemaining(r => (r == null ? r : Math.max(0, r - 1))), 1000);
    return () => clearInterval(t);
  }, []);

  // The server owns the clock: refresh it regularly, and right away when the local countdown hits zero.
  useEffect(() => {
    const t = setInterval(() => { if (!endedRef.current) client.view().then(apply).catch(() => {}); }, VIEW_REFRESH_MS);
    return () => clearInterval(t);
  }, [client, apply]);
  useEffect(() => {
    if (remaining === 0 && view?.stage?.active && !endedRef.current) client.view().then(apply).catch(() => {});
  }, [remaining]); // eslint-disable-line react-hooks/exhaustive-deps

  const act = async (kind, fn) => {
    if (busy || endedRef.current) return;
    setBusy(kind);
    try { await saveAll(); await fn(); } catch (err) { fail(err); } finally { setBusy(null); }
  };
  const runTests = () => act('tests', async () => {
    setNotice(null);
    const res = apply(await client.tests());
    if (res?.result) setTests(res.result);
  });
  const submitFix = () => act('submit', async () => {
    setNotice(null);
    const res = apply(await client.submit());
    if (res?.result) setNotice({ tone: res.result.fixed ? 'success' : 'error', text: res.result.message });
    await refreshFiles();
  });
  const submitFeature = () => {
    if (!view?.feature?.plan) {
      setNotice({ tone: 'warning', text: 'Write your plan first: a few lines on what you’ll change and how you’ll test it.' });
      planRef.current?.focus();
      return;
    }
    const wroteTest = files.some(f => isTestFile(f.path) && f.changed)
      || Object.entries(docs.current).some(([p, d]) => isTestFile(p) && d.text !== d.saved);
    if (!wroteTest && !window.confirm('You haven’t added or changed a test yet. Submit the feature anyway?')) return;
    act('submit', async () => {
      setNotice(null);
      const res = apply(await client.submit());
      if (res?.result) setNotice({ tone: res.result.accepted ? 'success' : 'error', text: res.result.message });
      await refreshFiles();
    });
  };
  const finish = () => {
    const toFeature = view?.stage?.next === 'build';
    if (!window.confirm(toFeature ? 'Move on to the feature now? You can’t come back to the tickets.'
      : 'End the coding exercise now? You can’t come back to it.')) return;
    act('done', async () => { apply(await client.done()); });
  };
  const newFile = async () => {
    const path = (window.prompt(`New file (for example ${exampleTestPath(files.map(f => f.path))})`) || '').trim();
    if (!path) return;
    try {
      if (files.some(f => f.path === path)) { await openFile(path); return; }     // never empty an existing file
      const res = apply(await client.save(path, ''));
      if (!res?.result) return;
      record({ type: 'create', path });
      docs.current[path] = { text: '', saved: '', hash: res.result.hash || null };
      if (res?.result?.hash) record({ type: 'saved', path, hash: res.result.hash });
      setOpened(o => ({ ...o, [path]: '' }));
      await refreshFiles();
      setTabs(t => (t.includes(path) ? t : [...t, path]));
      setActive(path);
    } catch (err) { fail(err); }
  };
  const deleteFile = async (path) => {
    if (!window.confirm(`Delete ${path}?`)) return;
    try {
      apply(await client.remove(path));
      record({ type: 'delete', path });
      delete docs.current[path];
      setTabs(t => t.filter(p => p !== path));
      setActive(a => (a === path ? null : a));
      await refreshFiles();
    } catch (err) { fail(err); }
  };
  const closeTab = (path) => {
    setTabs(t => t.filter(p => p !== path));
    setActive(a => (a === path ? tabs.find(p => p !== path) || null : a));
  };
  const onEdit = (text, ev) => {
    if (!active || !docs.current[active]) return;
    docs.current[active].text = text;
    if (ev?.versionId) docs.current[active].version = ev.versionId;
    if (ev?.isFlush) record({ type: 'reload', path: active, v: ev.versionId, content: text });
    else if (ev?.changes?.length) {
      record({ type: 'edit', path: active, v: ev.versionId, changes: ev.changes.map(c => ({ o: c.rangeOffset, l: c.rangeLength, x: c.text })),
        ...(fromAssistant.current ? { by: 'assistant' } : {}), ...(ev.isUndoing || ev.isRedoing ? { u: 1 } : {}) });
    }
    setDirty(d => ({ ...d, [active]: text !== docs.current[active].saved }));
  };
  useEffect(() => { if (active) record({ type: 'open', path: active }); }, [active, record]);

  // ── the AI assistant ──
  const onEditorReady = useCallback((editor) => { editorRef.current = editor; }, []);
  /** What the assistant is sent with a question: the open file as the editor has it, the selection,
      and the last test run as the candidate saw it. */
  const getContext = () => {
    const ed = editorRef.current;
    const model = ed?.getModel();
    const sel = ed?.getSelection();
    const onActive = active && modelIs(model, active);
    const failing = (tests?.tests || []).filter(t => !t.passed && !t.skipped).slice(0, 8)
      .map(t => ({ name: `${t.module ? `${t.module}::` : ''}${t.name}`.slice(0, 300), message: (t.message || '').slice(0, 1500) }));
    return {
      open_path: active || null,
      open_content: active && docs.current[active] ? docs.current[active].text : null,
      selection: onActive && sel && !sel.isEmpty()
        ? { start_line: sel.startLineNumber, end_line: sel.endLineNumber, text: model.getValueInRange(sel).slice(0, 20000) } : null,
      tests: tests ? { passed: tests.passed, total: tests.total, timed_out: !!tests.timed_out, failing } : null,
    };
  };
  /** The editor showing `path` (opening the file first if needed), once it's switched to that file. */
  const editorOn = async (path) => {
    if (active !== path) await openFile(path);
    for (let i = 0; i < 60; i += 1) {
      if (modelIs(editorRef.current?.getModel(), path)) return editorRef.current;
      await new Promise(r => setTimeout(r, 25));
    }
    return null;
  };
  /** Apply a suggested change in the editor, as one undoable edit, and tell the server which lines it
      changed. If the candidate has edited those lines since, it no longer applies ("stale"). */
  const applyPatch = async (exchange, index) => {
    const patch = exchange.patches[index];
    const ed = await editorOn(patch.path);
    const model = ed?.getModel();
    const text = model ? model.getValue() : '';
    const at = text.indexOf(patch.find);
    if (!model || at < 0 || text.indexOf(patch.find, at + 1) >= 0) {
      setNotice({ tone: 'warning', text: 'That suggestion no longer matches your file, so it wasn’t applied.' });
      return apply(await client.decide(exchange.label, index, 'stale'));
    }
    const a = model.getPositionAt(at);
    const b = model.getPositionAt(at + patch.find.length);
    fromAssistant.current = true;
    try {
      ed.pushUndoStop();
      ed.executeEdits('assistant', [{ range: { startLineNumber: a.lineNumber, startColumn: a.column, endLineNumber: b.lineNumber, endColumn: b.column }, text: patch.replace, forceMoveMarkers: true }]);
      ed.pushUndoStop();
    } finally { fromAssistant.current = false; }
    const end = model.getPositionAt(at + patch.replace.length);
    const last = Math.max(a.lineNumber, end.column === 1 && end.lineNumber > a.lineNumber ? end.lineNumber - 1 : end.lineNumber);
    ed.setSelection({ startLineNumber: a.lineNumber, startColumn: 1, endLineNumber: last, endColumn: model.getLineMaxColumn(last) });
    ed.revealLinesInCenterIfOutsideViewport(a.lineNumber, last);
    ed.focus();
    return apply(await client.decide(exchange.label, index, 'applied', [a.lineNumber, last]));
  };
  const assistant = view?.assistant;
  const assistantOn = !readOnly && assistant && assistant.mode !== 'off';

  const activeTicket = view?.tickets?.find(t => t.status === 'active');
  const feature = view?.feature;
  const building = stageType === 'build';
  const twoParts = Boolean(view?.tickets?.length) && Boolean(feature || view?.stage?.next === 'build');
  const toFeature = view?.stage?.next === 'build';
  const locked = readOnly || ended;
  const low = remaining != null && remaining <= 120 && view?.stage?.active;

  return (
    <div className="relative flex-1 min-h-0 flex flex-col bg-ink text-cream">
      <div className="flex items-center gap-3 px-4 h-12 border-b border-white/[0.07] shrink-0">
        <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-signal-300 shrink-0">Coding exercise</span>
        {twoParts && <span className="hidden md:inline font-mono text-[10px] uppercase tracking-[0.14em] text-cream/55 shrink-0">Part {building ? 2 : 1} of 2 · {building ? 'Build a feature' : 'Bug tickets'}</span>}
        <span className="hidden sm:inline text-[13px] text-cream/75 truncate">{view?.task?.title}</span>
        {activeTicket && !building && <span className="hidden md:inline font-mono text-[10px] uppercase tracking-[0.14em] text-cream/45">Ticket {activeTicket.n} of {view.tickets.length}</span>}
        <span className={`ml-auto inline-flex items-center gap-1.5 font-mono text-[12.5px] tabular-nums ${low ? 'text-amber-300' : 'text-cream/80'}`} title={twoParts ? 'Time left in this part' : 'Time left in the coding exercise'}><Clock size={12} className="text-cream/40" />{clock(remaining)}</span>
        {assistantOn && (
          <button type="button" onClick={() => setShowAssistant(v => !v)} aria-pressed={showAssistant} title="The AI assistant: its rules are in the panel"
            className={`h-8 px-3 inline-flex items-center gap-1.5 border font-mono text-[10.5px] uppercase tracking-[0.12em] ${showAssistant ? 'border-signal-300/50 text-signal-100 bg-signal-300/[0.07]' : 'border-white/15 hover:border-white/35 text-cream/70'}`}>
            <Sparkles size={13} /> Assistant <span className="hidden md:inline normal-case tracking-normal font-sans text-[12px] tabular-nums text-cream/50">{assistant.left} left</span>
          </button>
        )}
        <button type="button" onClick={runTests} disabled={locked || !!busy}
          className="h-8 px-3 inline-flex items-center gap-1.5 border border-white/15 hover:border-white/35 font-mono text-[10.5px] uppercase tracking-[0.12em] disabled:opacity-40">
          {busy === 'tests' ? <Loader2 size={13} className="animate-spin" /> : <Play size={13} />} Run tests <kbd className="hidden lg:inline text-cream/35 normal-case">⌘↵</kbd>
        </button>
        <button type="button" onClick={building ? submitFeature : submitFix}
          disabled={locked || !!busy || (building ? feature?.status !== 'active' : !activeTicket)}
          className="h-8 px-3 inline-flex items-center gap-1.5 bg-brand-500 hover:bg-brand-400 text-white font-mono text-[10.5px] uppercase tracking-[0.12em] disabled:opacity-40">
          {busy === 'submit' ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />} {building ? 'Submit feature' : 'Submit fix'}
        </button>
        <button type="button" onClick={finish} disabled={locked || !!busy} title={toFeature ? 'Leave the tickets and move on to the feature' : 'End the coding exercise'}
          className="h-8 px-3 hidden sm:inline-flex items-center gap-1.5 border border-white/15 hover:border-white/35 text-cream/70 font-mono text-[10.5px] uppercase tracking-[0.12em] disabled:opacity-40">
          {toFeature ? <><SkipForward size={13} /> On to the feature</> : <><Flag size={13} /> I'm done</>}
        </button>
      </div>

      {notice && (
        <div role="status" className={`flex items-start gap-2 px-4 py-2 text-[13px] border-b ${notice.tone === 'success' ? 'bg-emerald-500/10 border-emerald-400/20 text-emerald-200' : notice.tone === 'warning' ? 'bg-amber-500/10 border-amber-400/20 text-amber-100' : 'bg-rose-500/10 border-rose-400/20 text-rose-200'}`}>
          {notice.tone === 'success' ? <CheckCircle2 size={15} className="mt-0.5 shrink-0" /> : <XCircle size={15} className="mt-0.5 shrink-0" />}
          <span className="flex-1">{notice.text}</span>
          <button type="button" aria-label="Dismiss" onClick={() => setNotice(null)} className="text-current/70 hover:text-current"><X size={14} /></button>
        </div>
      )}
      {buildBanner && building && !ended && (
        <div role="status" className="flex items-start gap-2 px-4 py-2.5 text-[13px] border-b bg-brand-500/10 border-brand-400/25 text-cream/85">
          <Hammer size={15} className="mt-0.5 shrink-0 text-brand-300" />
          <span className="flex-1"><span className="font-medium text-cream">Part 2: build a feature.</span> Its ticket is on the left. Write a short plan first, then build it and add tests for it.
            {' '}This part has {view.stage.minutes} minutes{assistantOn ? ', and the assistant has a fresh set of messages for it' : ''}.</span>
          <button type="button" aria-label="Dismiss" onClick={() => setBuildBanner(false)} className="text-cream/60 hover:text-cream"><X size={14} /></button>
        </div>
      )}

      <div className={`relative flex-1 min-h-0 grid grid-cols-1 md:grid-cols-[290px_1fr] ${assistantOn && showAssistant ? 'xl:grid-cols-[270px_1fr_380px]' : ''}`}>
        <aside className="min-h-0 overflow-y-auto border-b md:border-b-0 md:border-r border-white/[0.07] max-h-[40vh] md:max-h-none">
          {!view && <Section title="Tickets"><p className="px-4 text-[12.5px] text-cream/40">Loading…</p></Section>}
          {feature && (
            <Section title="Feature">
              <Feature feature={feature} />
              <Plan key={feature.n} feature={feature} client={client} onResponse={apply} disabled={locked || !building}
                gate={assistantOn && assistant.plan_gate} inputRef={planRef} />
            </Section>
          )}
          {view?.tickets?.length > 0 && (
            <Section title={feature ? 'Bug tickets' : 'Tickets'}>
              <Tickets tickets={view.tickets} />
              {toFeature && <p className="px-4 pt-2 text-[11.5px] text-cream/40">After the tickets: a small feature to build.</p>}
            </Section>
          )}
          <Section title="Files" action={!locked && <button type="button" onClick={newFile} aria-label="New file" className="hover:text-cream"><FilePlus2 size={13} /></button>}>
            <FileTree files={files} active={active} dirty={dirty} onOpen={p => openFile(p).catch(fail)} onDelete={deleteFile} disabled={locked} />
          </Section>
          <p className="px-4 py-3 text-[11.5px] leading-relaxed text-cream/40">
            {building
              ? 'Plan it, build it, and add tests for it: how well your tests catch mistakes is part of the work. Submit feature checks it against the ticket with tests you can’t see.'
              : 'Reproduce the problem, find the cause, and fix it. Adding a test for it is a good idea. Submit fix checks the ticket with tests you can’t see.'}
          </p>
        </aside>

        <section className="min-w-0 min-h-0 flex flex-col">
          <div className="flex items-end h-9 border-b border-white/[0.07] overflow-x-auto shrink-0">
            {tabs.map(p => (
              <div key={p} className={`group flex items-center gap-1.5 h-full px-3 border-r border-white/[0.06] text-[12px] cursor-pointer whitespace-nowrap ${active === p ? 'bg-white/[0.06] text-cream' : 'text-cream/50 hover:text-cream'}`} onClick={() => setActive(p)}>
                <span>{p.split('/').pop()}</span>
                {dirty[p] && <span className="w-1.5 h-1.5 rounded-full bg-signal-300" title="Not saved yet" />}
                <button type="button" aria-label={`Close ${p}`} onClick={e => { e.stopPropagation(); closeTab(p); }} className="opacity-40 group-hover:opacity-100 hover:text-cream"><X size={12} /></button>
              </div>
            ))}
          </div>
          <div className="flex-1 min-h-[240px]">
            {active && opened[active] !== undefined ? (
              <Suspense fallback={<div className="h-full flex items-center justify-center"><Loader2 size={16} className="animate-spin text-cream/40" /></div>}>
                <CodeEditor path={active} defaultValue={opened[active]} onChange={onEdit} readOnly={locked}
                  onRun={runTests} onSave={() => saveAll().catch(fail)} onReady={onEditorReady}
                  onPaste={info => record({ type: 'paste', path: active, ...info })} />
              </Suspense>
            ) : (
              <div className="h-full flex items-center justify-center text-[13px] text-cream/35">Open a file on the left.</div>
            )}
          </div>
          <TestsPanel tests={tests} running={busy === 'tests'} />
        </section>

        {assistantOn && showAssistant && (
          <AssistantPanel client={client} summary={assistant} disabled={locked} getContext={getContext}
            onApply={applyPatch} onResponse={apply} onClose={() => setShowAssistant(false)}
            className="absolute xl:static inset-y-0 right-0 z-10 w-[min(380px,100%)] xl:w-auto shadow-[-12px_0_32px_rgba(0,0,0,0.45)] xl:shadow-none" />
        )}
      </div>

      {ended && (
        <div className="absolute inset-0 z-20 bg-ink/85 backdrop-blur-[2px] flex items-center justify-center p-6 overflow-y-auto">
          <div className={`${endedDetails ? 'max-w-2xl w-full' : 'max-w-md'} text-center my-auto`}>
            <CheckCircle2 size={30} strokeWidth={1.5} className="mx-auto text-emerald-300" />
            <p className="mt-4 display text-[26px]">{endedLabel}</p>
            {endedDetails ? <div className="mt-5">{endedDetails}</div> : (
              <ul className="mt-5 space-y-1 text-[13px] text-cream/65">
                {(view?.tickets || []).map(t => <li key={t.n}>Ticket {t.n}: {t.status === 'done' ? 'fixed' : (TICKET_STATE[t.status]?.[0] || t.status).toLowerCase()}</li>)}
                {view?.feature && <li>The feature: {(FEATURE_STATE[view.feature.status]?.[0] || view.feature.status).toLowerCase()}</li>}
              </ul>
            )}
            {endedActions && <div className="mt-6 flex justify-center gap-2">{endedActions}</div>}
          </div>
        </div>
      )}
    </div>
  );
}
