import React, { useCallback, useEffect, useState } from 'react';
import { ArrowLeft, Sparkles, Rocket, Save, XCircle, RefreshCw, ExternalLink, Link2, CheckCircle2, AlertCircle } from 'lucide-react';
import { api } from '../../lib/api';
import { Link } from '../../lib/router';
import { Card, Loading, Notice, Tabs, relativeTime } from '../../components/ui';
import { CopyLinkButton } from '../../components/interviews';
import { JobStatusBadge, SOURCE_LABEL } from '../../components/hiring';
import InterviewKitEditor from '../../components/InterviewKitEditor';
import { ApplicationsTable } from './JobsPage';

const FIELDS = ['title', 'department', 'location', 'workplace', 'employment_type', 'salary_range', 'summary', 'description', 'requirements'];

function Syndication({ job, onChange, setError }) {
  const [boards, setBoards] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api('/api/integrations').then(d => setBoards(d.integrations)).catch(() => setBoards([])); }, []);
  const connected = (boards || []).filter(b => b.connected);
  const retry = async (providers) => {
    setBusy(true);
    try { const d = await api(`/api/jobs/${job.id}/syndicate`, { method: 'POST', body: { providers } }); onChange(d.job); }
    catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  return (
    <Card title="Job boards" description="Published jobs are shared automatically to connected boards, linking back here to apply."
      actions={<Link to="/recruiter/job-boards" className="btn btn-ghost btn-sm"><Link2 size={14} /> Manage</Link>}>
      {boards === null ? <Loading /> : connected.length === 0 ? (
        <p className="text-body text-slate-600">No job boards connected. <Link to="/recruiter/job-boards" className="text-brand-700 font-medium">Connect LinkedIn, Naukri or others</Link> to post there automatically.</p>
      ) : (
        <ul className="space-y-2.5">
          {connected.map(b => {
            const s = job.syndication?.[b.id];
            return (
              <li key={b.id} className="flex items-center gap-3 text-body">
                <span className="flex-1 font-medium text-slate-800">{b.name}</span>
                {!s ? <span className="text-slate-500">{job.status === 'published' ? 'Not posted' : 'Posts when published'}</span>
                  : s.status === 'posted' ? <span className="inline-flex items-center gap-1 text-emerald-700"><CheckCircle2 size={14} /> Posted {relativeTime(s.at)}{s.external_url && <a href={s.external_url} target="_blank" rel="noreferrer" className="ml-1 text-brand-700"><ExternalLink size={13} /></a>}</span>
                  : s.status === 'closed' ? <span className="text-slate-600">Closed</span>
                  : <span className="inline-flex items-center gap-1 text-rose-600" title={s.error}><AlertCircle size={14} /> Failed</span>}
                {job.status === 'published' && s?.status !== 'posted' && <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={() => retry([b.id])}><RefreshCw size={13} /> {s ? 'Retry' : 'Post'}</button>}
              </li>
            );
          })}
          {Object.entries(job.syndication || {}).filter(([, s]) => s.status === 'failed').map(([p, s]) => <li key={p}><Notice tone="error">{SOURCE_LABEL[p] || p}: {s.error}</Notice></li>)}
        </ul>
      )}
    </Card>
  );
}

export default function JobDetailPage({ jobId }) {
  const [job, setJob] = useState(null);
  const [form, setForm] = useState(null);
  const [apps, setApps] = useState(null);
  const [tab, setTab] = useState(() => new URLSearchParams(window.location.search).get('tab') || 'post');
  const [kit, setKit] = useState(undefined);       // interview kit status for the tab label
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState(null);

  const load = useCallback(() => {
    api(`/api/jobs/${jobId}`).then(d => {
      setJob(d.job); setForm(Object.fromEntries(FIELDS.map(k => [k, d.job[k] || ''])));
      setKit(k => k === undefined ? d.job.kit : k);
      if (d.job.status !== 'draft') setTab(t => t === 'post' && d.job.applications > 0 ? 'applications' : t);
    }).catch(e => setError(e.message));
    api(`/api/applications?job_id=${jobId}`).then(d => setApps(d.applications)).catch(() => setApps([]));
  }, [jobId]);
  useEffect(() => { load(); }, [load]);

  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.value }));
  const dirty = job && form && FIELDS.some(k => (job[k] || '') !== form[k]);

  const save = async () => {
    setBusy('save'); setError('');
    try { const d = await api(`/api/jobs/${jobId}`, { method: 'PATCH', body: form }); setJob(j => ({ ...j, ...d.job })); setNotice({ tone: 'success', text: 'Saved.' }); return true; }
    catch (e) { setError(e.message); return false; } finally { setBusy(''); }
  };
  const draft = async () => {
    setBusy('draft'); setError('');
    try {
      const d = await api('/api/jobs/draft-description', { method: 'POST', body: {
        title: form.title, notes: [job.requisition_notes, form.description, form.requirements].filter(Boolean).join('\n'),
        department: form.department, location: form.location, employment_type: form.employment_type, workplace: form.workplace } });
      setForm(f => ({ ...f, summary: d.summary || f.summary, description: d.description || f.description, requirements: d.requirements || f.requirements }));
      setNotice({ tone: 'info', text: 'Draft written. Review it, edit anything that isn\'t right, then save.' });
    } catch (e) { setError(e.message); } finally { setBusy(''); }
  };
  const publish = async () => {
    if (dirty && !(await save())) return;
    setBusy('publish'); setError('');
    try {
      const d = await api(`/api/jobs/${jobId}/publish`, { method: 'POST' });
      setJob(d.job);
      const failed = Object.entries(d.syndication || {}).filter(([, s]) => s.status === 'failed').map(([p]) => SOURCE_LABEL[p] || p);
      const posted = Object.entries(d.syndication || {}).filter(([, s]) => s.status === 'posted').map(([p]) => SOURCE_LABEL[p] || p);
      setNotice(failed.length ? { tone: 'warning', text: `Live on the careers site. Posting failed on: ${failed.join(', ')}.` }
        : { tone: 'success', text: `Live on the careers site${posted.length ? ` and posted to ${posted.join(', ')}` : ''}.` });
    } catch (e) { setError(e.message); } finally { setBusy(''); }
  };
  const close = async () => {
    if (!window.confirm('Close this job? It will stop accepting applications.')) return;
    setBusy('close');
    try { const d = await api(`/api/jobs/${jobId}/close`, { method: 'POST' }); setJob(d.job); setNotice({ tone: 'info', text: 'Job closed.' }); }
    catch (e) { setError(e.message); } finally { setBusy(''); }
  };

  if (!job || !form) return error ? <Notice tone="error">{error}</Notice> : <Loading />;
  const publicUrl = job.public_url || `${window.location.origin}/careers/${job.slug}`;

  return (
    <>
      <Link to="/recruiter/jobs?tab=jobs" className="inline-flex items-center gap-1.5 text-body text-slate-600 hover:text-slate-800 mb-3"><ArrowLeft size={14} /> Jobs</Link>
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between mb-5">
        <div className="min-w-0">
          <div className="flex items-center gap-2"><h1 className="display text-page sm:text-page-lg text-slate-950 truncate">{job.title}</h1><JobStatusBadge status={job.status} /></div>
          <p className="mt-1 text-body text-slate-600">
            {job.hiring_manager ? `Requested by ${job.hiring_manager.name}` : 'Created by recruiting'}
            {job.published_at && ` · Published ${relativeTime(job.published_at)}`}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {job.status === 'published' && <><a href={publicUrl} target="_blank" rel="noreferrer" className="btn btn-secondary"><ExternalLink size={16} /> View post</a><CopyLinkButton url={publicUrl} label="Copy link" /></>}
          {job.status === 'published' ? <button type="button" className="btn btn-danger" onClick={close} disabled={!!busy}><XCircle size={16} /> Close job</button>
            : <button type="button" className="btn btn-primary" onClick={publish} disabled={!!busy}><Rocket size={16} /> {busy === 'publish' ? 'Publishing…' : job.status === 'closed' ? 'Reopen & publish' : 'Publish'}</button>}
        </div>
      </div>
      {error && <div className="mb-4"><Notice tone="error" onClose={() => setError('')}>{error}</Notice></div>}
      {notice && <div className="mb-4"><Notice tone={notice.tone} onClose={() => setNotice(null)}>{notice.text}</Notice></div>}

      <div className="mb-4"><Tabs value={tab} onChange={setTab} tabs={[
        { id: 'post', label: 'Job post' },
        { id: 'kit', label: 'Interview kit', note: kit ? (kit.status === 'approved' ? `v${kit.version}` : 'Draft') : undefined },
        { id: 'applications', label: 'Applications', count: apps?.length },
      ]} /></div>

      {tab === 'kit' ? (
        <InterviewKitEditor jobId={jobId} onKitChange={k => setKit(k ? { status: k.status, version: k.version } : null)} />
      ) : tab === 'applications' ? (
        <Card bodyClassName="p-0">{apps === null ? <Loading /> : <ApplicationsTable applications={apps} showJob={false} />}</Card>
      ) : (
        <div className="grid lg:grid-cols-[1fr_320px] gap-5 items-start">
          <Card title="Job post" description="This is what candidates see on the careers site."
            actions={<button type="button" className="btn btn-secondary btn-sm" onClick={draft} disabled={!!busy || form.title.trim().length < 2}><Sparkles size={14} /> {busy === 'draft' ? 'Writing…' : 'Write with AI'}</button>}>
            <div className="space-y-4">
              <div><label className="label" htmlFor="j-title">Job title</label><input id="j-title" className="input" value={form.title} onChange={set('title')} /></div>
              <div className="grid sm:grid-cols-3 gap-4">
                <div><label className="label" htmlFor="j-dept">Team</label><input id="j-dept" className="input" value={form.department} onChange={set('department')} /></div>
                <div><label className="label" htmlFor="j-loc">Location</label><input id="j-loc" className="input" value={form.location} onChange={set('location')} /></div>
                <div><label className="label" htmlFor="j-sal">Salary range <span className="font-normal text-slate-500">(optional)</span></label><input id="j-sal" className="input" placeholder="₹30–40 LPA" value={form.salary_range} onChange={set('salary_range')} /></div>
                <div><label className="label" htmlFor="j-wp">Workplace</label><select id="j-wp" className="input" value={form.workplace} onChange={set('workplace')}><option>On-site</option><option>Hybrid</option><option>Remote</option></select></div>
                <div><label className="label" htmlFor="j-type">Type</label><select id="j-type" className="input" value={form.employment_type} onChange={set('employment_type')}>{['Full-time', 'Part-time', 'Contract', 'Internship', 'Temporary'].map(t => <option key={t}>{t}</option>)}</select></div>
              </div>
              <div><label className="label" htmlFor="j-sum">Short summary</label><textarea id="j-sum" rows={2} className="input" placeholder="Two sentences shown in job listings and on LinkedIn." value={form.summary} onChange={set('summary')} /></div>
              <div><label className="label" htmlFor="j-desc">Description</label><textarea id="j-desc" rows={12} className="input" placeholder={'About the role…\n\nWhat you\'ll do:\n- …'} value={form.description} onChange={set('description')} /></div>
              <div><label className="label" htmlFor="j-req">Requirements</label><textarea id="j-req" rows={8} className="input" placeholder={'- 5+ years of …\n- Nice to have: …'} value={form.requirements} onChange={set('requirements')} /></div>
              <p className="text-caption text-slate-600">Tip: start lines with "- " for bullet points. The AI drafts the interview kit from the description and requirements.</p>
              <div className="flex justify-end"><button type="button" className="btn btn-primary" onClick={save} disabled={!dirty || !!busy}><Save size={16} /> {busy === 'save' ? 'Saving…' : 'Save changes'}</button></div>
            </div>
          </Card>
          <div className="space-y-5">
            <Syndication job={job} onChange={setJob} setError={setError} />
            <Card title="At a glance">
              <dl className="text-body space-y-2">
                <div className="flex justify-between"><dt className="text-slate-600">Applicants</dt><dd className="font-medium tabular-nums">{apps?.length ?? '—'}</dd></div>
                <div className="flex justify-between"><dt className="text-slate-600">New</dt><dd className="font-medium tabular-nums">{apps?.filter(a => a.status === 'new').length ?? '—'}</dd></div>
                <div className="flex justify-between"><dt className="text-slate-600">Interviewing</dt><dd className="font-medium tabular-nums">{apps?.filter(a => a.status === 'interviewing').length ?? '—'}</dd></div>
                <div className="flex justify-between"><dt className="text-slate-600">Hired</dt><dd className="font-medium tabular-nums">{apps?.filter(a => a.status === 'hired').length ?? '—'}</dd></div>
              </dl>
            </Card>
          </div>
        </div>
      )}
    </>
  );
}
