import React, { useState } from 'react';
import { ClipboardCheck } from 'lucide-react';
import { PageHeader, Card, EmptyState, Loading, Notice, Tabs } from '../../components/ui';
import { InterviewTable, useInterviews } from '../../components/interviews';

export default function ReviewListPage() {
  const { interviews, loading, error } = useInterviews({ poll: 30000 });
  const [tab, setTab] = useState('awaiting');

  const completed = interviews
    .filter(i => i.status === 'COMPLETED')
    .sort((a, b) => (b.ended_at || b.slot_iso || '').localeCompare(a.ended_at || a.slot_iso || ''));
  const groups = {
    awaiting: completed.filter(i => !i.decision && (i.questions_answered || 0) > 0),
    decided: completed.filter(i => i.decision),
    all: completed,
  };

  return (
    <>
      <PageHeader title="Interview reviews" description="Every completed interview with the AI assessment and your decision." />
      {error && <div className="mb-4"><Notice tone="error">{error}</Notice></div>}
      <Card bodyClassName="p-0">
        <div className="px-5 pt-2">
          <Tabs value={tab} onChange={setTab} tabs={[
            { id: 'awaiting', label: 'Awaiting decision', count: groups.awaiting.length },
            { id: 'decided', label: 'Decided', count: groups.decided.length },
            { id: 'all', label: 'All completed', count: groups.all.length },
          ]} />
        </div>
        {loading ? <Loading /> : (
          <InterviewTable interviews={groups[tab]} mode="manager"
            empty={<EmptyState icon={ClipboardCheck} title={tab === 'awaiting' ? "You're all caught up" : 'Nothing here yet'} />} />
        )}
      </Card>
    </>
  );
}
