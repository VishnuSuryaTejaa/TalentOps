import React, { useEffect, useState } from 'react';
import { Mail, Activity } from 'lucide-react';
import { api } from '../../lib/api';
import { PageHeader, Card, Loading, Notice, Tabs, EmptyState, formatDateTime } from '../../components/ui';

const EMAIL_STATUS = {
  sent: 'bg-emerald-50 text-emerald-700 ring-emerald-600/20',
  not_configured: 'bg-amber-50 text-amber-700 ring-amber-600/20',
  delivery_error: 'bg-rose-50 text-rose-700 ring-rose-600/20',
};
const EMAIL_LABEL = { sent: 'Delivered', not_configured: 'Not sent (no SMTP)', delivery_error: 'Failed' };

export default function AuditPage() {
  const [tab, setTab] = useState('emails');
  const [emails, setEmails] = useState(null);
  const [events, setEvents] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    api('/api/admin/emails?limit=100').then(d => setEmails(d.emails)).catch(e => setError(e.message));
    api('/api/admin/activity?limit=100').then(d => setEvents(d.events)).catch(e => setError(e.message));
  }, []);

  return (
    <>
      <PageHeader title="Email & activity log" description="Every email the system tried to send, and recent system events." />
      {error && <div className="mb-4"><Notice tone="error">{error}</Notice></div>}
      <Card bodyClassName="p-0">
        <div className="px-5 pt-2">
          <Tabs value={tab} onChange={setTab} tabs={[
            { id: 'emails', label: 'Emails', count: emails?.length },
            { id: 'activity', label: 'Activity', count: events?.length },
          ]} />
        </div>
        {tab === 'emails' && (emails === null ? <Loading /> : emails.length === 0 ? <EmptyState icon={Mail} title="No emails yet" /> : (
          <div className="overflow-x-auto">
            <table className="w-full text-body">
              <thead><tr className="text-left text-caption font-medium text-slate-600 border-b border-slate-100">
                <th className="px-5 py-2.5">To</th><th className="px-3 py-2.5">Subject</th><th className="px-3 py-2.5">Status</th><th className="px-5 py-2.5">When</th>
              </tr></thead>
              <tbody className="divide-y divide-slate-100">
                {emails.map((e, i) => (
                  <tr key={e.id || i}>
                    <td className="px-5 py-2.5 text-slate-900">{e.to}</td>
                    <td className="px-3 py-2.5 text-slate-600 max-w-md truncate">{e.subject}</td>
                    <td className="px-3 py-2.5"><span className={`badge ring-1 ring-inset ${EMAIL_STATUS[e.status] || 'bg-slate-100 text-slate-700 ring-slate-500/20'}`}>{EMAIL_LABEL[e.status] || e.status}</span></td>
                    <td className="px-5 py-2.5 text-slate-600 whitespace-nowrap">{formatDateTime(e.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
        {tab === 'activity' && (events === null ? <Loading /> : events.length === 0 ? <EmptyState icon={Activity} title="No activity yet" /> : (
          <ul className="divide-y divide-slate-100">
            {events.map((e, i) => (
              <li key={i} className="flex items-center gap-4 px-5 py-2.5 text-body">
                <span className="flex-1 text-slate-800">{(e.event_type || '').replace(/_/g, ' ')}</span>
                <span className="text-caption text-slate-600 hidden sm:inline">{e.source}</span>
                <span className="text-caption text-slate-600 whitespace-nowrap">{formatDateTime(e.created_at)}</span>
              </li>
            ))}
          </ul>
        ))}
      </Card>
    </>
  );
}
