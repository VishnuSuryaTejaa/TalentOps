import React, { useEffect, useState } from 'react';
import { CheckCircle2, AlertTriangle } from 'lucide-react';
import { api } from '../../lib/api';
import { navigate } from '../../lib/router';
import { InkStrip, PageHeader, Card, Loading, Notice, relativeTime } from '../../components/ui';

export default function AdminOverview() {
  const [status, setStatus] = useState(null);
  const [summary, setSummary] = useState(null);
  const [users, setUsers] = useState([]);
  const [activity, setActivity] = useState([]);
  const [error, setError] = useState('');

  useEffect(() => {
    Promise.all([
      api('/api/admin/status'),
      api('/api/dashboard/summary'),
      api('/api/admin/users'),
      api('/api/admin/activity?limit=8'),
    ]).then(([s, sum, u, a]) => { setStatus(s); setSummary(sum); setUsers(u.users); setActivity(a.events); })
      .catch(e => setError(e.message));
  }, []);

  if (error) return <Notice tone="error">{error}</Notice>;
  if (!status || !summary) return <Loading />;

  const problems = status.checks.filter(c => !c.ok);
  const c = summary.counts;

  return (
    <>
      <PageHeader title="System health" description={`Environment: ${status.environment}${status.offline_mode ? ' · offline mode' : ''}`} />

      <div className="mb-6">
        {problems.length === 0
          ? <Notice tone="success">All systems are configured and reachable.</Notice>
          : <Notice tone="warning">{problems.length} item{problems.length > 1 ? 's need' : ' needs'} attention: {problems.map(p => p.label).join(', ')}.</Notice>}
      </div>

      <InkStrip caption="Workspace" items={[
        { label: 'Staff accounts', value: users.filter(u => u.active).length, hint: 'Active users', onClick: () => navigate('/admin/users') },
        { label: 'Candidates', value: c.candidates, hint: 'In the database' },
        { label: 'Upcoming', value: c.upcoming, hint: 'Interviews scheduled' },
        { label: 'Awaiting decision', value: c.awaiting_decision, hint: 'With hiring managers' },
      ]} />

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        <Card title="Services" description="Configuration and connectivity" className="xl:col-span-2" bodyClassName="p-0">
          <ul className="divide-y divide-slate-100">
            {status.checks.map(check => (
              <li key={check.id} className="flex items-start gap-3 px-5 py-3.5">
                {check.ok ? <CheckCircle2 size={18} className="text-emerald-500 mt-0.5 shrink-0" /> : <AlertTriangle size={18} className="text-amber-500 mt-0.5 shrink-0" />}
                <div className="min-w-0">
                  <p className="text-body font-medium text-slate-900">{check.label}</p>
                  <p className="text-caption text-slate-600 break-words">{check.detail}</p>
                </div>
              </li>
            ))}
          </ul>
        </Card>

        <Card title="Recent activity" bodyClassName="p-0" actions={<button type="button" className="btn btn-ghost btn-sm" onClick={() => navigate('/admin/audit')}>View all</button>}>
          {activity.length === 0 ? <p className="px-5 py-6 text-body text-slate-600">No activity recorded.</p> : (
            <ul className="divide-y divide-slate-100">
              {activity.map((e, i) => (
                <li key={i} className="px-5 py-2.5">
                  <p className="text-body text-slate-800">{(e.event_type || '').replace(/_/g, ' ')}</p>
                  <p className="text-caption text-slate-600">{e.source} · {relativeTime(e.created_at)}</p>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}
