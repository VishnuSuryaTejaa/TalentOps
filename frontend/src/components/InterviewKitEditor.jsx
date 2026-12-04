import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Sparkles, LayoutList, Save, ShieldCheck, Plus, Trash2, ArrowUp, ArrowDown, ChevronRight, Fingerprint, UserCheck, Clock } from 'lucide-react';
import { api } from '../lib/api';
import { Card, Loading, Notice, Pill, Spinner, relativeTime } from './ui';

/* Interview kit editor: the structured interview every candidate for a job gets.
   The AI drafts it from the job post, people edit it, and the hiring manager approves it.
   Approval freezes a version (fingerprinted); interviews scheduled afterwards use that version. */

const LEVELS = [
  ['1', 'No evidence'],
  ['2', 'Partial'],
  ['3', 'Meets the bar'],
  ['4', 'Exceeds'],
];
const ROLE_LABEL = { hiring_manager: 'hiring manager', recruiter: 'recruiter', admin: 'admin' };

const contentOf = (kit) => kit ? JSON.parse(JSON.stringify({
  competencies: kit.competencies || [], questions: kit.questions || [], settings: kit.settings || { max_follow_ups: 2 },
})) : null;

const asText = (list) => (list || []).join('\n');
const asList = (text) => text.split('\n');

export function KitStatusPill({ kit }) {
  if (!kit) return <Pill tone="slate">No kit yet</Pill>;
  if (kit.status === 'approved') return <Pill tone="emerald">Approved · v{kit.version}</Pill>;
  return <Pill tone="amber">Draft · v{kit.version}</Pill>;
}

export default function InterviewKitEditor({ jobId, onKitChange }) {
  const [data, setData] = useState(null);
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState('load');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState(null);
  const [open, setOpen] = useState(() => new Set());
  const notify = useRef(onKitChange);
  useEffect(() => { notify.current = onKitChange; }, [onKitChange]);

  const apply = useCallback((d) => {
    setData(d);
    setDraft(contentOf(d.kit));
    notify.current?.(d.kit);
  }, []);

  useEffect(() => {
    api(`/api/jobs/${jobId}/kit`).then(apply).catch(e => setError(e.message)).finally(() => setBusy(''));
  }, [jobId, apply]);

  const kit = data?.kit;
  const dirty = useMemo(() => kit && draft && JSON.stringify(contentOf(kit)) !== JSON.stringify(draft), [kit, draft]);
  const names = useMemo(() => Object.fromEntries((draft?.competencies || []).map(c => [c.id, c.name || 'Untitled'])), [draft]);
  const weightTotal = Math.round((draft?.competencies || []).reduce((s, c) => s + (Number(c.weight) || 0), 0) * 100);

  const run = async (label, fn, success) => {
    setBusy(label); setError(''); setNotice(null);
    try { const d = await fn(); apply(d); if (success) setNotice({ tone: 'success', text: success(d) }); return d; }
    catch (e) { setError(e.message); return null; }
    finally { setBusy(''); }
  };

  const generate = (source) => {
    if (kit && !window.confirm(source === 'ai'
      ? 'Replace the current draft with a new AI draft? Your unsaved and saved edits to this draft will be lost.'
      : 'Replace the current draft with the general kit?')) return;
    run(source, () => api(`/api/jobs/${jobId}/kit/draft`, { method: 'POST', body: { source } }),
      () => source === 'ai' ? 'Draft ready. Read every question and rating level, change anything that doesn\'t fit this job, then approve it.'
        : 'Started from the general kit. Tailor it to this job, then approve it.');
  };
  const save = () => run('save', () => api(`/api/jobs/${jobId}/kit`, { method: 'PUT', body: draft }),
    (d) => d.kit.status === 'approved' ? 'No changes from the approved version.' : `Saved as draft v${d.kit.version}.`);
  const approve = async () => {
    let current = data;
    if (dirty) {
      current = await run('save', () => api(`/api/jobs/${jobId}/kit`, { method: 'PUT', body: draft }));
      if (!current) return;
    }
    run('approve', () => api(`/api/jobs/${jobId}/kit/approve`, { method: 'POST', body: { content_hash: current.kit.content_hash } }),
      (d) => `Approved v${d.kit.version}. New interviews for this job use it.`);
  };

  /* ── edit helpers ───────────────────────────────────────────────────── */
  const setComp = (i, patch) => setDraft(d => ({ ...d, competencies: d.competencies.map((c, k) => k === i ? { ...c, ...patch } : c) }));
  const setAnchor = (i, level, text) => setDraft(d => ({ ...d, competencies: d.competencies.map((c, k) => k === i ? { ...c, anchors: { ...c.anchors, [level]: text } } : c) }));
  const addComp = () => {
    const id = `tmp_${Date.now().toString(36)}`;
    setDraft(d => ({ ...d, competencies: [...d.competencies, { id, name: '', description: '', weight: 0.15, must_have: false, anchors: { 1: '', 2: '', 3: '', 4: '' } }] }));
    setOpen(s => new Set(s).add(id));
  };
  const removeComp = (i) => setDraft(d => {
    const gone = d.competencies[i].id;
    return { ...d, competencies: d.competencies.filter((_, k) => k !== i),
      questions: d.questions.map(q => ({ ...q, competency_ids: q.competency_ids.filter(id => id !== gone) })) };
  });
  const setQ = (i, patch) => setDraft(d => ({ ...d, questions: d.questions.map((q, k) => k === i ? { ...q, ...patch } : q) }));
  const toggleQComp = (i, id) => setDraft(d => ({ ...d, questions: d.questions.map((q, k) => k !== i ? q : {
    ...q, competency_ids: q.competency_ids.includes(id) ? q.competency_ids.filter(x => x !== id) : [...q.competency_ids, id] }) }));
  const setResume = (i, on) => setDraft(d => ({ ...d, questions: d.questions.map((q, k) => ({ ...q, kind: k === i ? (on ? 'resume' : 'core') : (on ? 'core' : q.kind) })) }));
  const moveQ = (i, dir) => setDraft(d => {
    const qs = [...d.questions]; const j = i + dir;
    if (j < 0 || j >= qs.length) return d;
    [qs[i], qs[j]] = [qs[j], qs[i]];
    return { ...d, questions: qs };
  });
  const addQ = () => setDraft(d => ({ ...d, questions: [...d.questions, { id: '', text: '', competency_ids: [], kind: 'core', good_answer: [], follow_up_hints: [] }] }));
  const removeQ = (i) => setDraft(d => ({ ...d, questions: d.questions.filter((_, k) => k !== i) }));
  const toggleOpen = (key) => setOpen(s => { const n = new Set(s); if (n.has(key)) n.delete(key); else n.add(key); return n; });

  if (busy === 'load' && !data) return <Card><Loading label="Loading the interview kit…" /></Card>;

  /* ── no kit yet ─────────────────────────────────────────────────────── */
  if (!kit) {
    return (
      <Card title="Interview kit" description="The structured interview every candidate for this job gets.">
        {error && <div className="mb-4"><Notice tone="error" onClose={() => setError('')}>{error}</Notice></div>}
        <div className="max-w-2xl">
          <p className="text-[14px] text-slate-700 leading-relaxed">
            A kit lists the <strong className="font-semibold text-slate-900">competencies</strong> this job is assessed on, each with a
            1–4 rating scale, and the <strong className="font-semibold text-slate-900">questions</strong> every candidate is asked, in the same order.
            The AI interviewer can follow up on vague answers, but it can't change the questions. That is what makes
            scores comparable between candidates.
          </p>
          <ol className="mt-4 grid sm:grid-cols-3 gap-3 text-[12.5px] text-slate-600">
            {[['1', 'Draft', 'The AI drafts the kit from the job post.'], ['2', 'Review', 'Edit questions, weights and rating levels.'], ['3', 'Approve', 'The hiring manager approves. Interviews can then be scheduled.']].map(([n, t, d]) => (
              <li key={n} className="rounded-[12px] border hairline p-3">
                <span className="font-mono text-[10px] text-slate-400">0{n}</span>
                <p className="font-medium text-slate-900 mt-1">{t}</p>
                <p className="mt-0.5">{d}</p>
              </li>
            ))}
          </ol>
          <div className="mt-5 flex flex-wrap gap-2">
            <button type="button" className="btn btn-primary" onClick={() => generate('ai')} disabled={!!busy}>
              {busy === 'ai' ? <Spinner size={16} className="text-white" /> : <Sparkles size={16} />} {busy === 'ai' ? 'Drafting… about 10 seconds' : 'Draft with AI'}
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => generate('general')} disabled={!!busy}>
              <LayoutList size={16} /> Start from the general kit
            </button>
          </div>
        </div>
      </Card>
    );
  }

  /* ── kit ────────────────────────────────────────────────────────────── */
  const approvedBy = kit.approved_by;
  const waiting = !data.can_approve && kit.status !== 'approved';
  const origin = kit.origin === 'ai' ? 'Drafted by AI' : kit.origin === 'general' ? 'Started from the general kit' : 'Written by hand';

  return (
    <div className="space-y-5">
      <Card bodyClassName="p-5">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-[15px] font-semibold text-slate-950">Interview kit</h2>
              <KitStatusPill kit={kit} />
              {dirty && <Pill tone="orange">Unsaved changes</Pill>}
            </div>
            <p className="mt-1.5 text-[12.5px] text-slate-500 flex flex-wrap items-center gap-x-3 gap-y-1">
              <span>{origin}{kit.edited && kit.updated_by ? `, edited by ${kit.updated_by.name}` : ''}</span>
              {approvedBy && <span className="inline-flex items-center gap-1"><UserCheck size={12} /> Approved by {approvedBy.name} ({ROLE_LABEL[approvedBy.role] || approvedBy.role}) {relativeTime(kit.approved_at)}</span>}
              {kit.approved_hash && <span className="inline-flex items-center gap-1 font-mono text-[11px]" title="SHA-256 fingerprint of the approved kit. Every interview records the fingerprint it used."><Fingerprint size={12} /> {kit.approved_hash.slice(0, 10)}</span>}
            </p>
            {kit.status !== 'approved' && kit.approved_version && (
              <p className="mt-2 text-[12.5px] text-amber-800">New interviews still use approved v{kit.approved_version} until this draft is approved.</p>
            )}
          </div>
          <div className="flex flex-wrap gap-2 shrink-0">
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => generate('ai')} disabled={!!busy}>
              {busy === 'ai' ? <Spinner size={14} /> : <Sparkles size={14} />} Redraft with AI
            </button>
            <button type="button" className="btn btn-secondary btn-sm" onClick={save} disabled={!dirty || !!busy}>
              {busy === 'save' ? <Spinner size={14} /> : <Save size={14} />} Save draft
            </button>
            {data.can_approve && (kit.status !== 'approved' || dirty) && (
              <button type="button" className="btn btn-accent btn-sm" onClick={approve} disabled={!!busy}>
                {busy === 'approve' ? <Spinner size={14} className="text-white" /> : <ShieldCheck size={14} />} Approve {dirty ? 'changes' : `v${kit.version}`}
              </button>
            )}
          </div>
        </div>
        {waiting && (
          <div className="mt-4"><Notice tone="info"><span className="inline-flex items-center gap-1.5"><Clock size={13} /> Waiting for {data.approver?.name || 'the hiring manager'} to approve this kit.</span> Save your changes. They'll see it on their Hiring requests page.</Notice></div>
        )}
        {error && <div className="mt-4"><Notice tone="error" onClose={() => setError('')}>{error}</Notice></div>}
        {notice && <div className="mt-4"><Notice tone={notice.tone} onClose={() => setNotice(null)}>{notice.text}</Notice></div>}
        {(data.warnings || []).length > 0 && !dirty && (
          <div className="mt-4 space-y-2">{data.warnings.map(w => <Notice key={w} tone="warning">{w}</Notice>)}</div>
        )}
      </Card>

      {/* competencies */}
      <Card title={`Competencies (${draft.competencies.length})`}
        description={`What every answer is rated on. Weights currently add up to ${weightTotal}%; they're scaled to 100% when saved.`}
        actions={<button type="button" className="btn btn-ghost btn-sm" onClick={addComp} disabled={draft.competencies.length >= 8}><Plus size={14} /> Add</button>}
        bodyClassName="divide-y divide-slate-100">
        {draft.competencies.map((c, i) => {
          const isOpen = open.has(c.id);
          return (
            <div key={c.id} className="px-5 py-4">
              <div className="grid grid-cols-1 sm:grid-cols-[1fr_96px_auto_auto] gap-3 sm:items-end">
                <div>
                  <label className="label" htmlFor={`c-name-${i}`}>Competency</label>
                  <input id={`c-name-${i}`} className="input" value={c.name} placeholder="e.g. API design" onChange={e => setComp(i, { name: e.target.value })} />
                </div>
                <div>
                  <label className="label" htmlFor={`c-w-${i}`}>Weight</label>
                  <div className="relative">
                    <input id={`c-w-${i}`} type="number" min="0" max="100" className="input pr-7 tabular-nums" value={Math.round((Number(c.weight) || 0) * 100)}
                      onChange={e => setComp(i, { weight: Math.max(0, Number(e.target.value) || 0) / 100 })} />
                    <span className="absolute right-3 top-1/2 -translate-y-1/2 text-[12px] text-slate-400">%</span>
                  </div>
                </div>
                <label className="flex items-center gap-2 h-10 text-[13px] text-slate-700 whitespace-nowrap">
                  <input type="checkbox" className="w-4 h-4" checked={!!c.must_have} onChange={e => setComp(i, { must_have: e.target.checked })} /> Must-have
                </label>
                <button type="button" className="btn btn-ghost btn-sm h-10 text-slate-400 hover:text-rose-600" onClick={() => removeComp(i)} disabled={draft.competencies.length <= 2} aria-label={`Remove ${c.name || 'competency'}`}><Trash2 size={15} /></button>
              </div>
              <input className="input mt-3" value={c.description} placeholder="One sentence: what this competency means for this job" onChange={e => setComp(i, { description: e.target.value })} aria-label="Description" />
              <button type="button" onClick={() => toggleOpen(c.id)} className="mt-3 inline-flex items-center gap-1.5 text-[12.5px] font-medium text-slate-600 hover:text-slate-950" aria-expanded={isOpen}>
                <ChevronRight size={14} className={`transition-transform ${isOpen ? 'rotate-90' : ''}`} /> Rating scale
                {!isOpen && c.anchors?.['3'] && <span className="font-normal text-slate-400 truncate max-w-[52ch]">· 3, meets the bar: {c.anchors['3']}</span>}
              </button>
              {isOpen && (
                <div className="mt-3 grid gap-2">
                  {LEVELS.map(([level, label]) => (
                    <div key={level} className="grid grid-cols-[92px_1fr] gap-3 items-start">
                      <span className="pt-2 text-[12px] text-slate-500"><span className="font-mono text-slate-900 mr-1.5">{level}</span>{label}</span>
                      <textarea rows={2} className="input text-[13px]" value={c.anchors?.[level] || ''} placeholder="What an answer at this level contains" aria-label={`Level ${level}: ${label}`}
                        onChange={e => setAnchor(i, level, e.target.value)} />
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </Card>

      {/* questions */}
      <Card title={`Questions (${draft.questions.length})`}
        description="Asked word for word, in this order. Shorter interviews keep the questions that cover must-haves first."
        actions={<button type="button" className="btn btn-ghost btn-sm" onClick={addQ} disabled={draft.questions.length >= 12}><Plus size={14} /> Add</button>}
        bodyClassName="divide-y divide-slate-100">
        {draft.questions.map((q, i) => {
          const key = `q-${i}`;
          const isOpen = open.has(key);
          return (
            <div key={i} className="px-5 py-4 grid grid-cols-[34px_1fr] gap-3">
              <span className="font-mono text-[11px] text-slate-400 pt-2.5">Q{String(i + 1).padStart(2, '0')}</span>
              <div className="min-w-0">
                <div className="flex gap-2">
                  <textarea rows={2} className="input flex-1" value={q.text} placeholder="The question, as the interviewer will say it" aria-label={`Question ${i + 1}`} onChange={e => setQ(i, { text: e.target.value })} />
                  <div className="flex flex-col gap-1">
                    <button type="button" className="btn btn-ghost btn-sm w-8 px-0" onClick={() => moveQ(i, -1)} disabled={i === 0} aria-label="Move up"><ArrowUp size={14} /></button>
                    <button type="button" className="btn btn-ghost btn-sm w-8 px-0" onClick={() => moveQ(i, 1)} disabled={i === draft.questions.length - 1} aria-label="Move down"><ArrowDown size={14} /></button>
                    <button type="button" className="btn btn-ghost btn-sm w-8 px-0 text-slate-400 hover:text-rose-600" onClick={() => removeQ(i)} disabled={draft.questions.length <= 3} aria-label={`Remove question ${i + 1}`}><Trash2 size={14} /></button>
                  </div>
                </div>
                <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                  <span className="text-[11.5px] text-slate-500 mr-1">Rates:</span>
                  {draft.competencies.map(c => (
                    <button key={c.id} type="button" className="chip" aria-pressed={q.competency_ids.includes(c.id)} onClick={() => toggleQComp(i, c.id)}>{names[c.id]}</button>
                  ))}
                  {q.competency_ids.length === 0 && <span className="text-[11.5px] text-rose-600">Pick at least one</span>}
                </div>
                <div className="mt-2.5 flex flex-wrap items-center gap-x-5 gap-y-2">
                  <label className="inline-flex items-center gap-2 text-[12.5px] text-slate-700">
                    <input type="checkbox" className="w-4 h-4" checked={q.kind === 'resume'} onChange={e => setResume(i, e.target.checked)} />
                    Resume-based <span className="text-slate-400">(adapted to a project on each candidate's resume)</span>
                  </label>
                  <button type="button" onClick={() => toggleOpen(key)} className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-slate-600 hover:text-slate-950" aria-expanded={isOpen}>
                    <ChevronRight size={14} className={`transition-transform ${isOpen ? 'rotate-90' : ''}`} /> Strong answer and follow-ups
                    {!isOpen && <span className="font-normal text-slate-400">· {(q.good_answer || []).filter(Boolean).length} points</span>}
                  </button>
                </div>
                {isOpen && (
                  <div className="mt-3 grid sm:grid-cols-2 gap-3">
                    <div>
                      <label className="label" htmlFor={`q-good-${i}`}>A strong answer includes</label>
                      <textarea id={`q-good-${i}`} rows={4} className="input text-[13px]" placeholder={'One point per line'} value={asText(q.good_answer)} onChange={e => setQ(i, { good_answer: asList(e.target.value) })} />
                      <p className="text-[11.5px] text-slate-400 mt-1">The interviewer uses this to spot gaps worth a follow-up. Candidates never see it.</p>
                    </div>
                    <div>
                      <label className="label" htmlFor={`q-fu-${i}`}>Follow-up ideas</label>
                      <textarea id={`q-fu-${i}`} rows={4} className="input text-[13px]" placeholder={'One per line'} value={asText(q.follow_up_hints)} onChange={e => setQ(i, { follow_up_hints: asList(e.target.value) })} />
                    </div>
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </Card>

      <Card title="Follow-ups">
        <div className="flex flex-wrap items-center gap-3 text-[13px] text-slate-700">
          <label htmlFor="kit-fu">Up to</label>
          <select id="kit-fu" className="input w-24" value={draft.settings?.max_follow_ups ?? 2} onChange={e => setDraft(d => ({ ...d, settings: { ...d.settings, max_follow_ups: Number(e.target.value) } }))}>
            {[0, 1, 2, 3].map(n => <option key={n} value={n}>{n}</option>)}
          </select>
          <span>follow-up questions per question, only when an answer is vague, skips something important or makes a claim worth checking. A note from someone observing the interview can add one more.</span>
        </div>
      </Card>

      {dirty && (
        <div className="sticky bottom-4 z-10 flex justify-end">
          <div className="card flex items-center gap-3 px-4 py-2.5 shadow-lg">
            <span className="text-[12.5px] text-slate-600">You have unsaved changes.</span>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setDraft(contentOf(kit))} disabled={!!busy}>Discard</button>
            <button type="button" className="btn btn-primary btn-sm" onClick={save} disabled={!!busy}>{busy === 'save' ? <Spinner size={14} className="text-white" /> : <Save size={14} />} Save draft</button>
          </div>
        </div>
      )}
    </div>
  );
}
