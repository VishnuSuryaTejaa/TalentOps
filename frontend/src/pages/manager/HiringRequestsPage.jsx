import React, { useCallback, useEffect, useState } from 'react';
import { Plus, Briefcase, ExternalLink, ShieldCheck } from 'lucide-react';
import { api } from '../../lib/api';
import { Link } from '../../lib/router';
import { PageHeader, Card, Loading, Notice, EmptyState, Modal, Pill, formatDateTime } from '../../components/ui';
import { RequestStatusBadge, PriorityBadge } from '../../components/hiring';

const EMPTY = { title: '', department: '', location: '', workplace: 'On-site', employment_type: 'Full-time', headcount: 1, priority: 'normal', target_date: '', notes: '', assigned_to: '' };

export function NewRequestModal({ open, onClose, onCreated }) {
  const [form, setForm] = useState(EMPTY);
  const [recruiters, setRecruiters] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!open) return;
    setForm(EMPTY); setError('');
    api('/api/staff/recruiters').then(d => setRecruiters(d.recruiters)).catch(() => setRecruiters([]));
  }, [open]);
  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.value }));

  const submit = async (e) => {
    e.preventDefault();
    if (form.title.trim().length < 2) return setError('Enter the role you want to hire for.');
    setBusy(true); setError('');
    try {
      const d = await api('/api/requisitions', { method: 'POST', body: { ...form, headcount: Number(form.headcount) || 1 } });
      onCreated?.(d.requisition); onClose();
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };

  return (
    <Modal open={open} onClose={onClose} title="New hiring request" wide
      footer={<><button type="button" className="btn btn-secondary" onClick={onClose}>Cancel</button><button type="submit" form="req-form" className="btn btn-primary" disabled={busy}>{busy ? 'Sending…' : 'Send to recruiting'}</button></>}>
      <form id="req-form" onSubmit={submit} className="space-y-4">
        <p className="text-body text-slate-600">This becomes a task for recruiting: they'll write and post the job, then bring you interviewed candidates to decide on.</p>
        <div><label className="label" htmlFor="r-title">Hire for *</label><input id="r-title" className="input" placeholder="e.g. Senior Backend Engineer" value={form.title} onChange={set('title')} autoFocus /></div>
        <div className="grid sm:grid-cols-3 gap-4">
          <div><label className="label" htmlFor="r-dept">Team</label><input id="r-dept" className="input" placeholder="Engineering" value={form.department} onChange={set('department')} /></div>
          <div><label className="label" htmlFor="r-loc">Location</label><input id="r-loc" className="input" placeholder="Bengaluru" value={form.location} onChange={set('location')} /></div>
          <div><label className="label" htmlFor="r-wp">Workplace</label><select id="r-wp" className="input" value={form.workplace} onChange={set('workplace')}><option>On-site</option><option>Hybrid</option><option>Remote</option></select></div>
          <div><label className="label" htmlFor="r-type">Type</label><select id="r-type" className="input" value={form.employment_type} onChange={set('employment_type')}>{['Full-time', 'Part-time', 'Contract', 'Internship', 'Temporary'].map(t => <option key={t}>{t}</option>)}</select></div>
          <div><label className="label" htmlFor="r-hc">Openings</label><input id="r-hc" type="number" min={1} max={100} className="input" value={form.headcount} onChange={set('headcount')} /></div>
          <div><label className="label" htmlFor="r-pri">Priority</label><select id="r-pri" className="input" value={form.priority} onChange={set('priority')}><option value="low">Low</option><option value="normal">Normal</option><option value="high">High</option><option value="urgent">Urgent</option></select></div>
          <div><label className="label" htmlFor="r-date">Fill by</label><input id="r-date" type="date" className="input" value={form.target_date} onChange={set('target_date')} /></div>
          <div className="sm:col-span-2"><label className="label" htmlFor="r-as">Assign to</label>
            <select id="r-as" className="input" value={form.assigned_to} onChange={set('assigned_to')}>
              <option value="">Any recruiter</option>
              {recruiters.map(r => <option key={r.email} value={r.email}>{r.name} ({r.email})</option>)}
            </select>
          </div>
        </div>
        <div><label className="label" htmlFor="r-notes">What do you need?</label><textarea id="r-notes" rows={5} className="input" placeholder="Responsibilities, must-have skills, nice-to-haves, seniority, budget… Recruiting uses this to write the job post." value={form.notes} onChange={set('notes')} /></div>
        {error && <Notice tone="error">{error}</Notice>}
      </form>
    </Modal>
  );
}

export function useRequisitions() {
  const [items, setItems] = useState(null);
  const [error, setError] = useState('');
  const reload = useCallback(() => api('/api/requisitions').then(d => setItems(d.requisitions)).catch(e => setError(e.message)), []);
  useEffect(() => { reload(); }, [reload]);
  return { items, error, reload };
}

/** Interview kit status for a request's job, with the way in to review and approve it. */
function KitLine({ job }) {
  const kit = job.kit;
  const to = `/manager/jobs/${job.id}/kit`;
  if (!kit) {
    return <p className="mt-2 text-caption text-slate-600">Interview kit: not drafted yet. <Link to={to} className="text-brand-700 font-medium">Draft it now</Link></p>;
  }
  if (kit.status === 'draft') {
    return (
      <p className="mt-2 flex flex-wrap items-center gap-2 text-caption">
        <Pill tone="amber" pulse>Interview kit v{kit.version} needs your approval</Pill>
        <Link to={to} className="btn btn-secondary btn-sm"><ShieldCheck size={13} /> Review kit</Link>
        {kit.approved_version && <span className="text-slate-500">Interviews use v{kit.approved_version} until then.</span>}
      </p>
    );
  }
  return (
    <p className="mt-2 text-caption text-slate-600 flex flex-wrap items-center gap-2">
      <Pill tone="emerald">Interview kit v{kit.version} approved</Pill>
      <span>{kit.questions} questions · {kit.competencies} competencies</span>
      <Link to={to} className="text-brand-700 font-medium">View</Link>
    </p>
  );
}

export default function HiringRequestsPage() {
  const { items, error, reload } = useRequisitions();
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState('');

  const setStatus = async (r, status) => {
    try { await api(`/api/requisitions/${r.id}/status`, { method: 'POST', body: { status } }); reload(); }
    catch (e) { setNotice(e.message); }
  };

  return (
    <>
      <PageHeader title="Hiring requests" description="Ask recruiting to hire for a role and follow it from job post to hire."
        actions={<button type="button" className="btn btn-primary" onClick={() => setOpen(true)}><Plus size={16} /> New hiring request</button>} />
      {(error || notice) && <div className="mb-4"><Notice tone="error" onClose={() => setNotice('')}>{error || notice}</Notice></div>}
      <Card bodyClassName="p-0">
        {items === null ? <Loading /> : items.length === 0 ? (
          <EmptyState icon={Briefcase} title="No hiring requests yet" description="Raise a request and recruiting will post the job and start sourcing candidates."
            action={<button type="button" className="btn btn-primary" onClick={() => setOpen(true)}><Plus size={16} /> New hiring request</button>} />
        ) : (
          <ul className="divide-y divide-slate-100">
            {items.map(r => (
              <li key={r.id} className="px-5 py-4 flex flex-col md:flex-row md:items-center gap-3">
                <div className="flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-slate-900">{r.title}</span>
                    <RequestStatusBadge status={r.status} />
                    {r.priority !== 'normal' && <PriorityBadge priority={r.priority} />}
                  </div>
                  <p className="text-body text-slate-600 mt-0.5">
                    {[r.department, r.location, r.workplace, `${r.headcount} opening${r.headcount > 1 ? 's' : ''}`].filter(Boolean).join(' · ')}
                  </p>
                  <p className="text-caption text-slate-500 mt-1">
                    Raised {formatDateTime(r.created_at)} · {r.assigned_to ? `Recruiter: ${r.assigned_to.name}` : 'Waiting for a recruiter'}
                    {r.target_date && ` · Fill by ${r.target_date}`}
                  </p>
                  {r.job && <KitLine job={r.job} />}
                </div>
                <div className="flex items-center gap-4 text-body">
                  {r.job && <span className="text-slate-600"><span className="font-semibold tabular-nums text-slate-900">{r.applications}</span> applicants{r.hired ? `, ${r.hired} hired` : ''}</span>}
                  {r.job?.status === 'published' && <a className="btn btn-ghost btn-sm" href={`/careers/${r.job.slug}`} target="_blank" rel="noreferrer"><ExternalLink size={14} /> Job post</a>}
                  {['open', 'in_progress', 'posted'].includes(r.status) && <>
                    {r.job && <button type="button" className="btn btn-secondary btn-sm" onClick={() => setStatus(r, 'filled')}>Mark filled</button>}
                    <button type="button" className="btn btn-ghost btn-sm text-rose-600" onClick={() => setStatus(r, 'cancelled')}>Cancel</button>
                  </>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <NewRequestModal open={open} onClose={() => setOpen(false)} onCreated={() => reload()} />
    </>
  );
}
