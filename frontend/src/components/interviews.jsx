import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Copy, Check, ExternalLink, Mail, CalendarClock, XCircle, Square, MoreHorizontal, Eye, Accessibility } from 'lucide-react';
import { api } from '../lib/api';
import { Link } from '../lib/router';
import { Modal, Notice, StatusBadge, DecisionBadge, RecommendationBadge, Spinner, formatDateTime, relativeTime } from './ui';

const BROWSER_TZ = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
const DURATIONS = [15, 20, 30, 45, 60];
// Accommodations (app/rooms/accommodations.py): extra time stretches every stage's clock, not the interview.
const EXTRA_TIME = [['', 'No extra time'], ['1.25', '25% extra time'], ['1.5', '50% extra time'], ['2', 'Double time']];

/** The accommodations part of a form: extra time, typed answers and a note for the hiring team. */
function AdjustmentFields({ value, onChange, minutes, idPrefix = 'a' }) {
  const set = (k) => (e) => onChange({ ...value, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value });
  const factor = Number(value.extra_time) || 1;
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
      <div>
        <label htmlFor={`${idPrefix}-extra`} className="label">Extra time</label>
        <select id={`${idPrefix}-extra`} className="input" value={value.extra_time || ''} onChange={set('extra_time')}>
          {EXTRA_TIME.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        {factor > 1 && minutes ? <p className="text-caption text-slate-600 mt-1.5">The interview runs about {Math.ceil(minutes * factor)} minutes, with the same questions.</p> : null}
      </div>
      <label className="flex items-start gap-2 text-body text-slate-700 sm:mt-7">
        <input type="checkbox" className="w-4 h-4 mt-0.5 accent-brand-600" checked={Boolean(value.typed_answers)} onChange={set('typed_answers')} />
        <span>Typed answers <span className="block text-caption text-slate-600">They type instead of speaking. The questions are still spoken and shown.</span></span>
      </label>
      <div className="sm:col-span-2">
        <label htmlFor={`${idPrefix}-note`} className="label">Note for the hiring team <span className="font-normal text-slate-500">(optional, not shown to the candidate)</span></label>
        <input id={`${idPrefix}-note`} className="input" maxLength={300} placeholder="e.g. Asked for extra time by email" value={value.note || ''} onChange={set('note')} />
      </div>
    </div>
  );
}

const adjustmentsBody = (a) => ({ extra_time: a.extra_time ? Number(a.extra_time) : null, typed_answers: Boolean(a.typed_answers), note: (a.note || '').trim() });

function pad(n) { return String(n).padStart(2, '0'); }
export function toLocalInput(date) {
  const d = new Date(date);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
function defaultSlot() {
  const d = new Date(Date.now() + 60 * 60 * 1000);
  d.setMinutes(d.getMinutes() < 30 ? 30 : 60, 0, 0);
  return toLocalInput(d);
}

/**
 * Opens the interview as an observer (staff never join as the candidate). Same-origin path,
 * so the staff sign-in carries over to the new tab.
 */
export function ObserveLink({ iv, className = 'btn btn-secondary btn-sm' }) {
  if (!['SCHEDULED', 'WAITING', 'ACTIVE'].includes(iv.status)) return null;
  const live = iv.status === 'ACTIVE';
  return (
    <a href={`/interview/${iv.room_id}`} target="_blank" rel="noreferrer" className={className}
      title={live ? 'Watch the live interview and guide the interviewer' : 'Brief the interviewer and watch when it starts'}>
      {live ? <span className="relative inline-flex w-2 h-2"><span className="absolute inset-0 rounded-full bg-rose-500 animate-ping opacity-70" /><span className="relative w-2 h-2 rounded-full bg-rose-500" /></span> : <Eye size={14} />}
      {live ? 'Watch live' : 'Observe'}
    </a>
  );
}

/** Describe what happened to the invite email in plain words. */
export function emailOutcome(email) {
  switch (email?.status) {
    case 'sent': return { tone: 'success', text: 'The invitation was emailed to the candidate.' };
    case 'not_configured': return { tone: 'warning', text: "Email isn't set up on the server, so no invitation was sent. Copy the interview link and send it to the candidate yourself." };
    case 'delivery_error': return { tone: 'warning', text: `The invitation email failed (${email.error || 'unknown error'}). Copy the link and send it yourself.` };
    default: return null;
  }
}

/* ── data hook ──────────────────────────────────────────────────────────── */
export function useInterviews({ poll = 15000 } = {}) {
  const [data, setData] = useState({ interviews: [], email_configured: true });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const reload = useCallback(async () => {
    try {
      setData(await api('/api/interviews/scheduled'));
      setError('');
    } catch (e) { setError(e.message); } finally { setLoading(false); }
  }, []);
  useEffect(() => {
    reload();
    if (!poll) return undefined;
    const t = setInterval(reload, poll);
    return () => clearInterval(t);
  }, [reload, poll]);
  return { ...data, loading, error, reload };
}

/* ── copy link ──────────────────────────────────────────────────────────── */
export function CopyLinkButton({ url, label = 'Copy link', className = 'btn btn-secondary btn-sm' }) {
  const [copied, setCopied] = useState(false);
  return (
    <button type="button" className={className} onClick={async () => {
      try { await navigator.clipboard.writeText(url); setCopied(true); setTimeout(() => setCopied(false), 1500); } catch { /* ignore */ }
    }}>
      {copied ? <Check size={14} /> : <Copy size={14} />} {copied ? 'Copied' : label}
    </button>
  );
}

/* ── schedule dialog ────────────────────────────────────────────────────── */
export function ScheduleModal({ open, onClose, onScheduled, candidateId: presetCandidate = '', roleTitle: presetRole = '', jobDescription: presetJd = '', runId = '', applicationId = '', jobId = '' }) {
  const [candidates, setCandidates] = useState([]);
  const [form, setForm] = useState({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);
  const [kit, setKit] = useState(undefined);       // the job's interview kit (undefined = loading / no job)
  const [formats, setFormats] = useState([]);       // interview formats (stage templates) at this length

  useEffect(() => {
    if (!open) return;
    setForm({ candidateId: presetCandidate, roleTitle: presetRole, jd: presetJd, slot: defaultSlot(), duration: 30, tz: BROWSER_TZ, sendInvite: true, template: 'qa', adjust: {} });
    setError(''); setResult(null); setKit(undefined);
    api('/api/candidates').then(d => setCandidates(d.candidates || [])).catch(() => setCandidates([]));
    if (jobId) api(`/api/jobs/${jobId}/kit`).then(d => setKit(d.kit)).catch(() => setKit(null));
  }, [open, presetCandidate, presetRole, presetJd, jobId]);

  useEffect(() => {
    if (!open || !form.duration) return;
    api(`/api/interviews/formats?duration=${form.duration}`).then(d => setFormats(d.formats || [])).catch(() => setFormats([]));
  }, [open, form.duration]);

  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value }));
  const selected = candidates.find(c => c.id === form.candidateId);
  const format = formats.find(f => f.id === (form.template || 'qa'));
  const tasks = format?.tasks || [];             // coding tasks that fit the format, its own first
  const taskId = tasks.some(t => t.id === form.taskId) ? form.taskId : tasks[0]?.id || null;
  const timezones = useMemo(() => Array.from(new Set([BROWSER_TZ, 'UTC', 'Asia/Kolkata', 'America/New_York', 'America/Los_Angeles', 'Europe/London', 'Europe/Berlin', 'Asia/Singapore', 'Australia/Sydney'])), []);

  const submit = async (e) => {
    e.preventDefault();
    setError('');
    const when = new Date(form.slot);
    if (!form.candidateId) return setError('Choose a candidate.');
    if (!form.roleTitle?.trim()) return setError('Enter the role title.');
    if (Number.isNaN(when.getTime()) || when.getTime() < Date.now() - 60000) return setError('Pick a date and time in the future.');
    setBusy(true);
    try {
      const d = await api('/api/interviews/schedule', { method: 'POST', body: {
        candidate_id: form.candidateId, slot_iso: when.toISOString(), duration_minutes: Number(form.duration),
        timezone: form.tz, role_title: form.roleTitle.trim(), job_description: (form.jd || '').trim(),
        run_id: runId || null, send_invite: form.sendInvite, application_id: applicationId || null,
        template: form.template || 'qa', ai_policy: format?.assistant ? (form.aiPolicy || 'pair') : null,
        task_id: taskId,
        accommodations: adjustmentsBody(form.adjust || {}),
      } });
      setResult(d);
      onScheduled?.(d);
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };

  if (result) {
    const outcome = emailOutcome(result.email);
    return (
      <Modal open={open} onClose={onClose} title="Interview scheduled" footer={<button type="button" className="btn btn-primary" onClick={onClose}>Done</button>}>
        <div className="space-y-4">
          <p className="text-body text-slate-600">
            <span className="font-medium text-slate-900">{result.interview.candidate_name}</span> · {result.interview.role_title}<br />
            {formatDateTime(result.interview.slot_iso)} · {result.interview.length_minutes || result.interview.duration_minutes} minutes
            {result.interview.accommodations?.labels?.length ? <><br />Arranged: {result.interview.accommodations.labels.join(', ')}</> : null}
          </p>
          {outcome && <Notice tone={outcome.tone}>{outcome.text}</Notice>}
          <div>
            <p className="label">Candidate's interview link</p>
            <div className="flex gap-2">
              <input readOnly value={result.interview.room_url} className="input font-mono text-caption" onFocus={e => e.target.select()} />
              <CopyLinkButton url={result.interview.room_url} label="Copy" />
            </div>
            <p className="text-caption text-slate-600 mt-1.5">The room opens 15 minutes before the start time.</p>
          </div>
        </div>
      </Modal>
    );
  }

  return (
    <Modal open={open} onClose={onClose} title="Schedule an interview" wide
      footer={<>
        <button type="button" className="btn btn-secondary" onClick={onClose}>Cancel</button>
        <button type="submit" form="schedule-form" className="btn btn-primary" disabled={busy}>{busy && <Spinner size={16} className="text-white" />} Schedule interview</button>
      </>}>
      <form id="schedule-form" onSubmit={submit} className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        {error && <div className="sm:col-span-2"><Notice tone="error">{error}</Notice></div>}
        {jobId && kit !== undefined && (
          <div className="sm:col-span-2">
            {kit?.approved_version ? (
              <Notice tone="info">
                Questions come from the approved interview kit (v{kit.approved_version}). Every candidate for this job is asked the same ones.
                {kit.status !== 'approved' && ' A newer draft is waiting for approval.'}
              </Notice>
            ) : (
              <Notice tone="warning">
                This job's interview kit isn't approved yet, so the interview can't be scheduled.{' '}
                <a href={`/recruiter/jobs/${jobId}?tab=kit`} className="font-medium underline underline-offset-2">Open the interview kit</a>
              </Notice>
            )}
          </div>
        )}
        <div className="sm:col-span-2">
          <label htmlFor="s-cand" className="label">Candidate</label>
          <select id="s-cand" className="input" value={form.candidateId || ''} onChange={set('candidateId')}>
            <option value="">Select a candidate…</option>
            {candidates.map(c => <option key={c.id} value={c.id}>{c.name}{c.email ? ` — ${c.email}` : ' — no email'}</option>)}
          </select>
          {selected && !selected.email && <p className="text-caption text-rose-600 mt-1.5">This candidate has no email address, so they can't be invited.</p>}
        </div>
        <div>
          <label htmlFor="s-role" className="label">Role</label>
          <input id="s-role" className="input" placeholder="e.g. Senior Backend Engineer" value={form.roleTitle || ''} onChange={set('roleTitle')} />
        </div>
        <div>
          <label htmlFor="s-when" className="label">Date and time <span className="font-normal text-slate-500">({BROWSER_TZ})</span></label>
          <input id="s-when" type="datetime-local" className="input" value={form.slot || ''} onChange={set('slot')} />
        </div>
        <div>
          <label htmlFor="s-dur" className="label">Duration</label>
          <select id="s-dur" className="input" value={format && !format.flexible ? format.minutes : form.duration || 30} onChange={set('duration')}
            disabled={!!format && !format.flexible}>
            {DURATIONS.map(d => <option key={d} value={d}>{d} minutes</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="s-tz" className="label">Candidate's time zone</label>
          <select id="s-tz" className="input" value={form.tz || BROWSER_TZ} onChange={set('tz')}>
            {timezones.map(t => <option key={t} value={t}>{t}</option>)}
          </select>
        </div>
        {formats.length > 0 && (
          <div className="sm:col-span-2">
            <label htmlFor="s-format" className="label">Format</label>
            <select id="s-format" className="input" value={form.template || 'qa'} onChange={set('template')}>
              {formats.map(f => <option key={f.id} value={f.id} disabled={!f.available}>{f.name}{f.available ? '' : ` (needs ${f.waiting_for || 'parts not built yet'})`}</option>)}
            </select>
            {format && (
              <p className="text-caption text-slate-600 mt-1.5">
                {format.stages.map(st => `${st.label} ${st.minutes} min${st.scored ? '' : ' (not scored)'}`).join(' → ')}. {format.summary}
              </p>
            )}
          </div>
        )}
        {tasks.length > 1 && (
          <div className="sm:col-span-2">
            <label htmlFor="s-task" className="label">Coding task</label>
            <select id="s-task" className="input" value={taskId || ''} onChange={set('taskId')}>
              {tasks.map(t => <option key={t.id} value={t.id}>{t.title} ({t.stack})</option>)}
            </select>
            {tasks.find(t => t.id === taskId)?.summary && (
              <p className="text-caption text-slate-600 mt-1.5">{tasks.find(t => t.id === taskId).summary} Every task here is validated for this format.</p>
            )}
          </div>
        )}
        {format?.assistant && (
          <div className="sm:col-span-2">
            <label htmlFor="s-ai" className="label">AI assistant in the coding stage</label>
            <select id="s-ai" className="input" value={form.aiPolicy || 'pair'} onChange={set('aiPolicy')}>
              <option value="pair">Pair: explains, and suggests changes the candidate reviews</option>
              <option value="explain">Explain: explains code and errors, never writes code</option>
              <option value="off">Off: no assistant</option>
            </select>
            <p className="text-caption text-slate-600 mt-1.5">Every message and suggested change is logged for reviewers. The assistant never sees the hidden tests or which bugs were planted.</p>
          </div>
        )}
        {!jobId && (
          <div className="sm:col-span-2">
            <label htmlFor="s-jd" className="label">Role details <span className="font-normal text-slate-500">(optional, used when scoring)</span></label>
            <textarea id="s-jd" rows={3} className="input" placeholder="Skills and responsibilities the role needs…" value={form.jd || ''} onChange={set('jd')} />
            <p className="text-caption text-slate-600 mt-1.5">Interviews that aren't for a job post use the general interview kit: the same questions on experience, problem solving, ownership, communication and learning for everyone.</p>
          </div>
        )}
        <details className="sm:col-span-2 border border-slate-200 px-4 py-3" open={Boolean(form.adjust?.extra_time || form.adjust?.typed_answers)}>
          <summary className="cursor-pointer text-body font-medium text-slate-800">Adjustments for the candidate <span className="font-normal text-slate-600">(optional)</span></summary>
          <p className="text-caption text-slate-600 mt-1.5 mb-3">If the candidate asked for an accommodation. You can also set these later, until the interview starts; the invitation tells candidates to reply to ask for one.</p>
          <AdjustmentFields value={form.adjust || {}} onChange={(adjust) => setForm(f => ({ ...f, adjust }))}
            minutes={format && !format.flexible ? format.minutes : Number(form.duration) || 30} idPrefix="s" />
        </details>
        <label className="sm:col-span-2 flex items-center gap-2 text-body text-slate-700">
          <input type="checkbox" className="w-4 h-4 accent-brand-600" checked={Boolean(form.sendInvite)} onChange={set('sendInvite')} />
          Email the invitation to the candidate
        </label>
      </form>
    </Modal>
  );
}

/* ── reschedule dialog ──────────────────────────────────────────────────── */
export function RescheduleModal({ interview, onClose, onDone }) {
  const [slot, setSlot] = useState('');
  const [notify, setNotify] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (interview) { setSlot(interview.slot_iso && new Date(interview.slot_iso) > new Date() ? toLocalInput(interview.slot_iso) : defaultSlot()); setError(''); }
  }, [interview]);
  if (!interview) return null;
  const submit = async () => {
    const when = new Date(slot);
    if (Number.isNaN(when.getTime()) || when.getTime() < Date.now() - 60000) return setError('Pick a date and time in the future.');
    setBusy(true);
    try {
      const d = await api(`/api/interviews/${interview.room_id}/reschedule`, { method: 'POST', body: { slot_iso: when.toISOString(), notify } });
      onDone?.(d);
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  return (
    <Modal open title={`Reschedule ${interview.candidate_name}`} onClose={onClose}
      footer={<>
        <button type="button" className="btn btn-secondary" onClick={onClose}>Cancel</button>
        <button type="button" className="btn btn-primary" onClick={submit} disabled={busy}>{busy && <Spinner size={16} className="text-white" />} Save new time</button>
      </>}>
      <div className="space-y-4">
        {error && <Notice tone="error">{error}</Notice>}
        <div>
          <label htmlFor="r-when" className="label">New date and time <span className="font-normal text-slate-500">({BROWSER_TZ})</span></label>
          <input id="r-when" type="datetime-local" className="input" value={slot} onChange={e => setSlot(e.target.value)} />
        </div>
        <label className="flex items-center gap-2 text-body text-slate-700">
          <input type="checkbox" className="w-4 h-4 accent-brand-600" checked={notify} onChange={e => setNotify(e.target.checked)} />
          Email the candidate the new time
        </label>
      </div>
    </Modal>
  );
}

/* ── accommodations dialog ──────────────────────────────────────────────── */
export function AdjustmentsModal({ interview, onClose, onDone }) {
  const [value, setValue] = useState(() => {
    const a = interview.accommodations || {};
    return { extra_time: a.extra_time ? String(a.extra_time) : '', typed_answers: Boolean(a.typed_answers), note: a.note || '' };
  });
  const [notify, setNotify] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const submit = async () => {
    setBusy(true); setError('');
    try {
      const d = await api(`/api/interviews/${interview.room_id}/accommodations`, { method: 'POST', body: { ...adjustmentsBody(value), notify } });
      onDone?.(d);
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  return (
    <Modal open title={`Adjustments for ${interview.candidate_name}`} onClose={onClose}
      footer={<>
        <button type="button" className="btn btn-secondary" onClick={onClose}>Cancel</button>
        <button type="button" className="btn btn-primary" onClick={submit} disabled={busy}>{busy && <Spinner size={16} className="text-white" />} Save adjustments</button>
      </>}>
      <div className="space-y-4">
        {error && <Notice tone="error">{error}</Notice>}
        <p className="text-body text-slate-600">Accommodations apply to this interview only. Typed and spoken answers are rated the same way, and extra time gives more time for the same questions.</p>
        <AdjustmentFields value={value} onChange={setValue} minutes={interview.duration_minutes} idPrefix="m" />
        <label className="flex items-center gap-2 text-body text-slate-700">
          <input type="checkbox" className="w-4 h-4 accent-brand-600" checked={notify} onChange={e => setNotify(e.target.checked)} />
          Email the candidate the updated invitation
        </label>
      </div>
    </Modal>
  );
}

/* ── interview row actions (recruiter) ──────────────────────────────────── */
const MENU_HEIGHT = 200;   // the actions menu at its tallest (five items), for choosing whether it opens up or down

export function RecruiterActions({ iv, onChanged, onMessage }) {
  const [busy, setBusy] = useState(false);
  const [menu, setMenu] = useState(null);   // where the open menu sits (fixed, so the table's scroll box can't clip it)
  const [rescheduling, setRescheduling] = useState(false);
  const [adjusting, setAdjusting] = useState(false);
  const upcoming = iv.status === 'SCHEDULED' || iv.status === 'WAITING';
  const rebookable = upcoming || iv.status === 'MISSED';

  const run = async (fn, confirmText) => {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusy(true); setMenu(null);
    try { const r = await fn(); onMessage?.(r); onChanged?.(); } catch (e) { onMessage?.({ tone: 'error', text: e.message }); } finally { setBusy(false); }
  };

  const toggleMenu = (e) => {
    if (menu) { setMenu(null); return; }
    const r = e.currentTarget.getBoundingClientRect();
    const below = window.innerHeight - r.bottom;
    setMenu({ right: Math.max(8, window.innerWidth - r.right),
      ...(below < MENU_HEIGHT && r.top > below ? { bottom: window.innerHeight - r.top + 4 } : { top: r.bottom + 4 }) });
  };
  useEffect(() => {            // a fixed menu would float away from its row: close it on scroll or resize
    if (!menu) return undefined;
    const close = () => setMenu(null);
    window.addEventListener('scroll', close, true);
    window.addEventListener('resize', close);
    return () => { window.removeEventListener('scroll', close, true); window.removeEventListener('resize', close); };
  }, [menu]);

  return (
    <div className="flex items-center gap-1.5 justify-end">
      {busy && <Spinner size={16} />}
      <ObserveLink iv={iv} />
      {upcoming && <CopyLinkButton url={iv.room_url} />}
      {(iv.status === 'ACTIVE' || iv.status === 'INTERRUPTED') && (
        <button type="button" className="btn btn-danger btn-sm" disabled={busy}
          onClick={() => run(async () => { await api(`/api/rooms/${iv.room_id}/end?ended_by=recruiter`, { method: 'POST' }); return { tone: 'success', text: 'Interview ended. The answers so far are being evaluated.' }; },
            iv.status === 'ACTIVE' ? `End the live interview with ${iv.candidate_name}?` : 'Close this interrupted interview and evaluate the answers recorded so far?')}>
          <Square size={14} /> {iv.status === 'ACTIVE' ? 'End' : 'Close'}
        </button>
      )}
      {rebookable && (
        <div className="relative">
          <button type="button" className="btn btn-ghost btn-sm" aria-label="More actions" aria-expanded={!!menu} onClick={toggleMenu}><MoreHorizontal size={16} /></button>
          {menu && (
            <>
              <div className="fixed inset-0 z-10" onClick={() => setMenu(null)} />
              <div className="fixed w-48 card py-1 z-20 shadow-lg" style={menu}>
                {upcoming && <a href={`/interview/${iv.room_id}?as=candidate`} target="_blank" rel="noreferrer" className="flex items-center gap-2 px-3 py-2 text-body text-slate-700 hover:bg-slate-50"><ExternalLink size={14} /> Open candidate view</a>}
                {upcoming && <button type="button" className="w-full flex items-center gap-2 px-3 py-2 text-body text-slate-700 hover:bg-slate-50"
                  onClick={() => run(async () => { const d = await api(`/api/interviews/${iv.room_id}/resend-invite`, { method: 'POST' }); return emailOutcome(d.email) || { tone: 'success', text: 'Invitation resent.' }; })}><Mail size={14} /> Resend invitation</button>}
                <button type="button" className="w-full flex items-center gap-2 px-3 py-2 text-body text-slate-700 hover:bg-slate-50" onClick={() => { setMenu(null); setRescheduling(true); }}><CalendarClock size={14} /> Reschedule</button>
                {upcoming && <button type="button" className="w-full flex items-center gap-2 px-3 py-2 text-body text-slate-700 hover:bg-slate-50" onClick={() => { setMenu(null); setAdjusting(true); }}><Accessibility size={14} /> Adjustments</button>}
                <button type="button" className="w-full flex items-center gap-2 px-3 py-2 text-body text-rose-600 hover:bg-rose-50"
                  onClick={() => run(async () => { const d = await api(`/api/interviews/${iv.room_id}/cancel`, { method: 'POST', body: { notify: true } }); return { tone: 'success', text: d.email?.status === 'sent' ? 'Interview cancelled and the candidate was notified.' : 'Interview cancelled.' }; },
                    `Cancel the interview with ${iv.candidate_name}? They'll be emailed if email is set up.`)}><XCircle size={14} /> Cancel interview</button>
              </div>
            </>
          )}
        </div>
      )}
      <RescheduleModal interview={rescheduling ? iv : null} onClose={() => setRescheduling(false)}
        onDone={(d) => { setRescheduling(false); onMessage?.(emailOutcome(d.email) || { tone: 'success', text: 'Interview rescheduled.' }); onChanged?.(); }} />
      {adjusting && <AdjustmentsModal interview={iv} onClose={() => setAdjusting(false)}
        onDone={(d) => { setAdjusting(false); onMessage?.(emailOutcome(d.email) || { tone: 'success', text: 'Adjustments saved.' }); onChanged?.(); }} />}
    </div>
  );
}

/* ── interview table ────────────────────────────────────────────────────── */
export function InterviewTable({ interviews, mode = 'recruiter', onChanged, onMessage, empty }) {
  if (!interviews.length) return empty || null;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-body">
        <thead>
          <tr className="text-left text-caption font-medium text-slate-600 border-b border-slate-100">
            <th className="px-5 py-2.5">Candidate</th>
            <th className="px-3 py-2.5 hidden md:table-cell">Role</th>
            <th className="px-3 py-2.5">When</th>
            <th className="px-3 py-2.5">Status</th>
            {mode === 'manager' && <th className="px-3 py-2.5 hidden sm:table-cell">AI assessment</th>}
            {mode === 'manager' && <th className="px-3 py-2.5">Decision</th>}
            <th className="px-5 py-2.5 text-right"><span className="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {interviews.map(iv => (
            <tr key={iv.room_id} className="hover:bg-slate-50/60">
              <td className="px-5 py-3">
                <p className="font-medium text-slate-900">{iv.candidate_name}</p>
                <p className="text-caption text-slate-600 truncate max-w-[220px]">{iv.candidate_email || 'No email'}</p>
              </td>
              <td className="px-3 py-3 hidden md:table-cell text-slate-600">{iv.role_title}</td>
              <td className="px-3 py-3 whitespace-nowrap">
                <p className="text-slate-900">{formatDateTime(iv.slot_iso)}</p>
                <p className="text-caption text-slate-600">{iv.slot_iso ? relativeTime(iv.slot_iso) : ''} · {iv.length_minutes || iv.duration_minutes} min</p>
                {iv.accommodations?.labels?.length ? <p className="text-caption text-signal-700 mt-0.5">{iv.accommodations.labels.join(' · ')}</p> : null}
              </td>
              <td className="px-3 py-3">
                <StatusBadge status={iv.status} />
                {mode === 'recruiter' && (iv.status === 'SCHEDULED' || iv.status === 'WAITING') && iv.invite_status && iv.invite_status !== 'sent' && (
                  <p className="text-caption text-amber-600 mt-1">{iv.invite_status === 'skipped' ? 'Invite not sent' : 'Invite not delivered'}</p>
                )}
                {mode === 'recruiter' && iv.status === 'COMPLETED' && <div className="mt-1"><DecisionBadge decision={iv.decision?.decision} /></div>}
              </td>
              {mode === 'manager' && (
                <td className="px-3 py-3 hidden sm:table-cell">
                  {iv.ai_recommendation ? <><RecommendationBadge value={iv.ai_recommendation} />{iv.ai_score != null && <span className="ml-2 text-caption text-slate-600 tabular-nums">{iv.ai_score}/100</span>}</>
                    : <span className="text-caption text-slate-500">{iv.evaluation_status === 'pending' ? 'Evaluating…' : '—'}</span>}
                </td>
              )}
              {mode === 'manager' && <td className="px-3 py-3"><DecisionBadge decision={iv.decision?.decision} /></td>}
              <td className="px-5 py-3 text-right">
                {mode === 'manager'
                  ? <Link to={`/manager/review/${iv.room_id}`} className="btn btn-secondary btn-sm">{iv.decision ? 'View' : 'Review'}</Link>
                  : <RecruiterActions iv={iv} onChanged={onChanged} onMessage={onMessage} />}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
