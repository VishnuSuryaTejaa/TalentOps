import React, { useState } from 'react';
import { Plus, CalendarClock, RefreshCw } from 'lucide-react';
import { PageHeader, Card, EmptyState, Loading, Notice, Tabs } from '../../components/ui';
import { ScheduleModal, InterviewTable, useInterviews } from '../../components/interviews';

const FILTERS = [
  { id: 'upcoming', label: 'Upcoming & live', match: s => ['SCHEDULED', 'WAITING', 'ACTIVE', 'INTERRUPTED'].includes(s) },
  { id: 'completed', label: 'Completed', match: s => s === 'COMPLETED' },
  { id: 'missed', label: 'No-shows & cancelled', match: s => ['MISSED', 'CANCELLED'].includes(s) },
  { id: 'all', label: 'All', match: () => true },
];

export default function InterviewsPage() {
  const { interviews, email_configured: emailConfigured, loading, error, reload } = useInterviews();
  const [tab, setTab] = useState('upcoming');
  const [scheduling, setScheduling] = useState(false);
  const [message, setMessage] = useState(null);

  const filter = FILTERS.find(f => f.id === tab);
  let rows = interviews.filter(i => filter.match(i.status));
  if (tab === 'upcoming') rows = [...rows].sort((a, b) => (a.slot_iso || '9').localeCompare(b.slot_iso || '9'));

  return (
    <>
      <PageHeader title="Interviews" description="Schedule interviews, share links, and manage changes."
        actions={<>
          <button type="button" className="btn btn-secondary" onClick={reload}><RefreshCw size={16} /> Refresh</button>
          <button type="button" className="btn btn-primary" onClick={() => setScheduling(true)}><Plus size={16} /> Schedule interview</button>
        </>} />

      <div className="space-y-4">
        {!emailConfigured && <Notice tone="warning">Email isn't set up on the server, so invitations aren't delivered. Use <strong>Copy link</strong> to send each candidate their link.</Notice>}
        {message && <Notice tone={message.tone} onClose={() => setMessage(null)}>{message.text}</Notice>}
        {error && <Notice tone="error">{error}</Notice>}

        <Card bodyClassName="p-0">
          <div className="px-5 pt-2">
            <Tabs value={tab} onChange={setTab} tabs={FILTERS.map(f => ({ id: f.id, label: f.label, count: interviews.filter(i => f.match(i.status)).length }))} />
          </div>
          {loading ? <Loading /> : (
            <InterviewTable interviews={rows} mode="recruiter" onChanged={reload} onMessage={setMessage}
              empty={<EmptyState icon={CalendarClock} title="Nothing here" description={tab === 'upcoming' ? 'Schedule an interview to see it here.' : undefined} />} />
          )}
        </Card>
      </div>

      <ScheduleModal open={scheduling} onClose={() => setScheduling(false)} onScheduled={reload} />
    </>
  );
}
