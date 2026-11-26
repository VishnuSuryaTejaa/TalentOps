import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Plus, Briefcase, Inbox, ClipboardList, ExternalLink } from 'lucide-react';
import { api } from '../../lib/api';
import { navigate, Link } from '../../lib/router';
import { useAuth } from '../../lib/auth';
import { PageHeader, Card, Loading, Notice, EmptyState, Tabs, Avatar, formatDateTime, relativeTime } from '../../components/ui';
import { RequestStatusBadge, PriorityBadge, JobStatusBadge, AppStatusBadge, MatchBadge, SOURCE_LABEL, APP_STATUS } from '../../components/hiring';

function RequestsTab({ requests, reload, setError }) {
  const { user } = useAuth();
  const [busy, setBusy] = useState('');
  const active = requests.filter(r => ['open', 'in_progress', 'posted'].includes(r.status));
  const done = requests.filter(r => !['open', 'in_progress', 'posted'].includes(r.status));

  const createJob = async (r) => {
    setBusy(r.id);
    try {
      const d = await api('/api/jobs', { method: 'POST', body: { requisition_id: r.id } });
      navigate(`/recruiter/jobs/${d.job.id}`);
    } catch (e) { setError(e.message); setBusy(''); }
  };
  const accept = async (r) => {
    setBusy(r.id);
    try { await api(`/api/requisitions/${r.id}/accept`, { method: 'POST' }); reload(); } catch (e) { setError(e.message); } finally { setBusy(''); }
  };

  if (!requests.length) return <EmptyState icon={ClipboardList} title="No hiring requests" description="When a hiring manager asks to hire for a role, it shows up here as a task." />;
  const Row = (r) => (
    <li key={r.id} className="px-5 py-4 flex flex-col md:flex-row md:items-center gap-3">
      <div className="flex-1 min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-slate-900">{r.title}</span>
          <RequestStatusBadge status={r.status} />
          {r.priority !== 'normal' && <PriorityBadge priority={r.priority} />}
          {r.assigned_to?.email === user.email && r.status !== 'filled' && <span className="text-xs text-brand-600 font-medium">Assigned to you</span>}
        </div>
        <p className="text-sm text-slate-500 mt-0.5">{[r.department, r.location, r.workplace, r.employment_type, `${r.headcount} opening${r.headcount > 1 ? 's' : ''}`].filter(Boolean).join(' · ')}</p>
        {r.notes && <p className="text-sm text-slate-600 mt-1 line-clamp-2">{r.notes}</p>}
        <p className="text-xs text-slate-400 mt-1">From {r.requested_by.name} · {relativeTime(r.created_at)}{r.target_date && ` · Fill by ${r.target_date}`}{r.assigned_to && r.assigned_to.email !== user.email ? ` · ${r.assigned_to.name}` : ''}</p>
      </div>
      <div className="flex items-center gap-2">
        {r.job ? (
          <Link to={`/recruiter/jobs/${r.job.id}`} className="btn btn-secondary btn-sm">{r.job.status === 'draft' ? 'Finish job post' : `View job · ${r.applications} applicants`}</Link>
        ) : ['open', 'in_progress'].includes(r.status) && <>
          {r.status === 'open' && <button type="button" className="btn btn-ghost btn-sm" disabled={busy === r.id} onClick={() => accept(r)}>Take it</button>}
          <button type="button" className="btn btn-primary btn-sm" disabled={busy === r.id} onClick={() => createJob(r)}><Plus size={14} /> Create job post</button>
        </>}
      </div>
    </li>
  );
  return (
    <>
      <ul className="divide-y divide-slate-100">{active.map(Row)}</ul>
      {done.length > 0 && <><p className="px-5 pt-5 pb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">Closed</p><ul className="divide-y divide-slate-100 opacity-70">{done.map(Row)}</ul></>}
    </>
  );
}

function JobsTab({ jobs }) {
  if (!jobs.length) return <EmptyState icon={Briefcase} title="No job posts yet" description="Create a job post from a hiring request, or start one from scratch." />;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead><tr className="text-left text-xs font-medium text-slate-500 border-b border-slate-100">
          <th className="px-5 py-2.5">Job</th><th className="px-3 py-2.5">Status</th><th className="px-3 py-2.5">Applicants</th><th className="px-3 py-2.5 hidden md:table-cell">Job boards</th><th className="px-5 py-2.5 hidden sm:table-cell">Updated</th>
        </tr></thead>
        <tbody className="divide-y divide-slate-100">
          {jobs.map(j => (
            <tr key={j.id} className="hover:bg-slate-50 cursor-pointer" onClick={() => navigate(`/recruiter/jobs/${j.id}`)}>
              <td className="px-5 py-3"><Link to={`/recruiter/jobs/${j.id}`} className="font-medium text-slate-900 hover:text-brand-700">{j.title}</Link><p className="text-xs text-slate-500">{[j.department, j.location, j.workplace].filter(Boolean).join(' · ')}</p></td>
              <td className="px-3 py-3"><JobStatusBadge status={j.status} /></td>
              <td className="px-3 py-3 tabular-nums">{j.applications}{j.new_applications > 0 && <span className="ml-1.5 badge bg-sky-50 text-sky-700">{j.new_applications} new</span>}</td>
              <td className="px-3 py-3 hidden md:table-cell text-xs text-slate-500">{Object.entries(j.syndication || {}).filter(([, s]) => s.status === 'posted').map(([p]) => SOURCE_LABEL[p] || p).join(', ') || '—'}</td>
              <td className="px-5 py-3 hidden sm:table-cell text-slate-500 whitespace-nowrap">{relativeTime(j.updated_at || j.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ApplicationsTable({ applications, showJob = true }) {
  const [filter, setFilter] = useState('active');
  const list = useMemo(() => applications
    .filter(a => filter === 'all' || (filter === 'active' ? !['rejected', 'withdrawn', 'hired'].includes(a.status) : a.status === filter))
    .sort((a, b) => (b.screening?.score ?? -1) - (a.screening?.score ?? -1) || b.created_at.localeCompare(a.created_at)), [applications, filter]);
  if (!applications.length) return <EmptyState icon={Inbox} title="No applications yet" description="Applications from the careers site and job boards appear here." />;
  return (
    <>
      <div className="px-5 py-3 flex flex-wrap gap-1.5 border-b border-slate-100">
        {['active', 'all', ...Object.keys(APP_STATUS)].map(s => {
          const n = s === 'all' ? applications.length : s === 'active' ? applications.filter(a => !['rejected', 'withdrawn', 'hired'].includes(a.status)).length : applications.filter(a => a.status === s).length;
          if (!n && !['active', 'all'].includes(s)) return null;
          return <button key={s} type="button" onClick={() => setFilter(s)} className={`badge ring-1 ring-inset ${filter === s ? 'bg-brand-600 text-white ring-brand-600' : 'bg-white text-slate-600 ring-slate-200 hover:bg-slate-50'}`}>{s === 'active' ? 'In progress' : s === 'all' ? 'All' : APP_STATUS[s][0]} · {n}</button>;
        })}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-xs font-medium text-slate-500 border-b border-slate-100">
            <th className="px-5 py-2.5">Candidate</th>{showJob && <th className="px-3 py-2.5">Job</th>}<th className="px-3 py-2.5">AI match</th><th className="px-3 py-2.5">Status</th><th className="px-3 py-2.5 hidden md:table-cell">Source</th><th className="px-5 py-2.5 hidden sm:table-cell">Applied</th>
          </tr></thead>
          <tbody className="divide-y divide-slate-100">
            {list.map(a => (
              <tr key={a.id} className="hover:bg-slate-50 cursor-pointer" onClick={() => navigate(`/recruiter/applications/${a.id}`)}>
                <td className="px-5 py-3"><div className="flex items-center gap-2.5"><Avatar name={a.name} size="sm" /><div className="min-w-0"><Link to={`/recruiter/applications/${a.id}`} className="font-medium text-slate-900 hover:text-brand-700">{a.name}</Link><p className="text-xs text-slate-500 truncate">{a.email}</p></div></div></td>
                {showJob && <td className="px-3 py-3 text-slate-600">{a.job?.title || '—'}</td>}
                <td className="px-3 py-3"><MatchBadge screening={a.screening} /></td>
                <td className="px-3 py-3"><AppStatusBadge status={a.status} /></td>
                <td className="px-3 py-3 hidden md:table-cell text-slate-500">{SOURCE_LABEL[a.source] || a.source}</td>
                <td className="px-5 py-3 hidden sm:table-cell text-slate-500 whitespace-nowrap">{formatDateTime(a.created_at, { weekday: undefined })}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!list.length && <p className="px-5 py-6 text-sm text-slate-500">No applications with this status.</p>}
      </div>
    </>
  );
}

export default function JobsPage() {
  const [tab, setTab] = useState(() => new URLSearchParams(window.location.search).get('tab') || 'requests');
  const [requests, setRequests] = useState(null);
  const [jobs, setJobs] = useState(null);
  const [apps, setApps] = useState(null);
  const [error, setError] = useState('');
  const [careersUrl] = useState(`${window.location.origin}/careers`);

  const reload = useCallback(() => {
    api('/api/requisitions').then(d => setRequests(d.requisitions)).catch(e => setError(e.message));
    api('/api/jobs').then(d => setJobs(d.jobs)).catch(e => setError(e.message));
    api('/api/applications').then(d => setApps(d.applications)).catch(e => setError(e.message));
  }, []);
  useEffect(() => { reload(); }, [reload]);
  useEffect(() => {
    // Screening runs in the background after someone applies; refresh while any is pending.
    if (!apps?.some(a => ['pending', 'running'].includes(a.screening?.status))) return undefined;
    const t = setTimeout(() => api('/api/applications').then(d => setApps(d.applications)).catch(() => {}), 4000);
    return () => clearTimeout(t);
  }, [apps]);

  const newJob = async () => {
    try { const d = await api('/api/jobs', { method: 'POST', body: { title: 'Untitled job' } }); navigate(`/recruiter/jobs/${d.job.id}`); }
    catch (e) { setError(e.message); }
  };
  const openRequests = requests?.filter(r => r.status === 'open').length;

  return (
    <>
      <PageHeader title="Jobs" description="Turn hiring requests into job posts, publish them, and review who applies."
        actions={<>
          <a href={careersUrl} target="_blank" rel="noreferrer" className="btn btn-secondary"><ExternalLink size={16} /> Careers site</a>
          <button type="button" className="btn btn-primary" onClick={newJob}><Plus size={16} /> New job post</button>
        </>} />
      {error && <div className="mb-4"><Notice tone="error" onClose={() => setError('')}>{error}</Notice></div>}
      <Card bodyClassName="p-0">
        <div className="px-5 pt-2">
          <Tabs value={tab} onChange={setTab} tabs={[
            { id: 'requests', label: 'Hiring requests', count: openRequests || undefined },
            { id: 'jobs', label: 'Job posts', count: jobs?.length },
            { id: 'applications', label: 'Applications', count: apps?.length },
          ]} />
        </div>
        {tab === 'requests' && (requests === null ? <Loading /> : <RequestsTab requests={requests} reload={reload} setError={setError} />)}
        {tab === 'jobs' && (jobs === null ? <Loading /> : <JobsTab jobs={jobs} />)}
        {tab === 'applications' && (apps === null ? <Loading /> : <ApplicationsTable applications={apps} />)}
      </Card>
    </>
  );
}
