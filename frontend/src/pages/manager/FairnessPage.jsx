import React, { useEffect, useMemo, useState } from 'react';
import { Scale, ShieldCheck, AlertTriangle } from 'lucide-react';
import { api } from '../../lib/api';
import { PageHeader, Card, EmptyState, Loading, Notice } from '../../components/ui';
import { useInterviews } from '../../components/interviews';

export default function FairnessPage() {
  const { interviews, loading: loadingRoles } = useInterviews({ poll: 0 });
  const roles = useMemo(() => {
    const map = new Map();
    interviews.forEach(i => { if (i.role_id && !map.has(i.role_id)) map.set(i.role_id, i.role_title); });
    return [...map.entries()].map(([id, title]) => ({ id, title }));
  }, [interviews]);
  const [roleId, setRoleId] = useState('');
  const [data, setData] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => { if (!roleId && roles.length) setRoleId(roles[0].id); }, [roles, roleId]);
  useEffect(() => {
    if (!roleId) return;
    setData(null); setError('');
    api(`/api/fairness/heatmap?role_id=${encodeURIComponent(roleId)}`).then(setData).catch(e => setError(e.message));
  }, [roleId]);

  const dimensions = useMemo(() => {
    const groups = {};
    (data?.cells || []).forEach(c => { (groups[c.dimension] ||= []).push(c); });
    return groups;
  }, [data]);

  return (
    <>
      <PageHeader title="Fairness" description="Checks whether question difficulty stays consistent across candidate groups." />
      <div className="space-y-6">
        <Notice tone="info">Groups smaller than the anonymity threshold are hidden so no individual can be identified. Only aggregate numbers are shown.</Notice>
        <Card>
          <label htmlFor="f-role" className="label">Role</label>
          {loadingRoles ? <Loading /> : roles.length === 0 ? <p className="text-body text-slate-600">No roles with interviews yet.</p> : (
            <select id="f-role" className="input max-w-md" value={roleId} onChange={e => setRoleId(e.target.value)}>
              {roles.map(r => <option key={r.id} value={r.id}>{r.title}</option>)}
            </select>
          )}
        </Card>
        {error && <Notice tone="error">{error}</Notice>}
        {roleId && !data && !error && <Card><Loading /></Card>}
        {data && (
          <>
            {data.drift_alerts?.length > 0 ? (
              <Notice tone="warning"><strong>{data.drift_alerts.length} group(s)</strong> received noticeably different question difficulty than average. Review the interview rubric for this role.</Notice>
            ) : data.cells?.length > 0 && <Notice tone="success">No difficulty drift detected between groups for this role.</Notice>}
            {(!data.cells || data.cells.length === 0) ? (
              <Card><EmptyState icon={Scale} title="Not enough data yet" description="Fairness analysis needs voluntary demographic data and enough interviews for this role." /></Card>
            ) : Object.entries(dimensions).map(([dim, cells]) => (
              <Card key={dim} title={dim.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase())} description={`Average question difficulty (overall ${data.overall_mean})`} bodyClassName="p-0">
                <ul className="divide-y divide-slate-100">
                  {cells.map(c => {
                    const drift = data.drift_alerts?.some(a => a.dimension === c.dimension && a.value === c.value);
                    return (
                      <li key={c.value} className="flex items-center gap-4 px-5 py-3 text-body">
                        <span className="flex-1 text-slate-700">{c.value}</span>
                        {c.suppressed ? <span className="text-caption text-slate-500 flex items-center gap-1"><ShieldCheck size={13} /> Hidden (small group)</span> : (
                          <>
                            <span className="text-caption text-slate-600">n = {c.n}</span>
                            <span className={`tabular-nums font-medium w-14 text-right ${drift ? 'text-amber-600' : 'text-slate-900'}`}>{c.mean_difficulty}</span>
                            {drift && <AlertTriangle size={15} className="text-amber-500" aria-label="Drift detected" />}
                          </>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </Card>
            ))}
          </>
        )}
      </div>
    </>
  );
}
