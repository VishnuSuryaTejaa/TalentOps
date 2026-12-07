import React, { useEffect, useState } from 'react';
import { Inbox, CalendarClock, ArrowRight } from 'lucide-react';
import { api } from '../../lib/api';
import { useAuth } from '../../lib/auth';
import { Link, navigate } from '../../lib/router';
import { InkStrip, PageHeader, Card, EmptyState, Loading, Notice, DecisionBadge, RecommendationBadge, StatusBadge, formatDateTime, relativeTime } from '../../components/ui';
import { useInterviews, ObserveLink } from '../../components/interviews';
import { RequestStatusBadge } from '../../components/hiring';
import { NewRequestModal, useRequisitions } from './HiringRequestsPage';
import { Plus, Briefcase } from 'lucide-react';

function HiringRequestsCard() {
  const { items, reload } = useRequisitions();
  const [open, setOpen] = useState(false);
  const active = (items || []).filter(r => ['open', 'in_progress', 'posted'].includes(r.status));
  return (
    <Card title="Your hiring requests" description="Roles you've asked recruiting to fill" className="mb-6" bodyClassName="p-0"
      actions={<><Link to="/manager/requests" className="btn btn-ghost btn-sm">View all</Link><button type="button" className="btn btn-primary btn-sm" onClick={() => setOpen(true)}><Plus size={14} /> New request</button></>}>
      {items === null ? <Loading /> : active.length === 0 ? (
        <EmptyState icon={Briefcase} title="No open hiring requests" description="Need to grow the team? Raise a request and recruiting will post the job." />
      ) : (
        <ul className="divide-y divide-slate-100">
          {active.slice(0, 5).map(r => (
            <li key={r.id} className="flex items-center gap-3 px-5 py-3">
              <div className="flex-1 min-w-0"><p className="font-medium text-slate-900 truncate">{r.title}</p><p className="text-caption text-slate-600">{r.assigned_to ? r.assigned_to.name : 'Waiting for a recruiter'} · raised {relativeTime(r.created_at)}</p></div>
              {r.job && <span className="text-body text-slate-600 tabular-nums">{r.applications} applicants</span>}
              <RequestStatusBadge status={r.status} />
            </li>
          ))}
        </ul>
      )}
      <NewRequestModal open={open} onClose={() => setOpen(false)} onCreated={reload} />
    </Card>
  );
}

export default function ManagerOverview() {
  const { user } = useAuth();
  const [summary, setSummary] = useState(null);
  const [error, setError] = useState('');
  const { interviews } = useInterviews({ poll: 30000 });

  useEffect(() => {
    const load = () => api('/api/dashboard/summary').then(setSummary).catch(e => setError(e.message));
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, []);

  if (error) return <Notice tone="error">{error}</Notice>;
  if (!summary) return <Loading />;

  const byId = Object.fromEntries(interviews.map(i => [i.room_id, i]));
  const queue = summary.awaiting_decision.map(i => byId[i.room_id] || i);
  const d = summary.decisions;

  return (
    <>
      <PageHeader title={`Welcome back, ${user.name.split(' ')[0]}`} description="Review completed AI interviews and record your hiring decisions."
        actions={queue.length > 0 && <button type="button" className="btn btn-primary" onClick={() => navigate(`/manager/review/${queue[0].room_id}`)}>Start reviewing <ArrowRight size={16} /></button>} />

      <InkStrip caption="Decisions" items={[
        { label: 'Awaiting you', value: summary.counts.awaiting_decision, hint: 'Completed interviews to review', onClick: () => navigate('/manager/interviews') },
        { label: 'Hired / advanced', value: (d.hire || 0) + (d.advance || 0), hint: 'Moved forward' },
        { label: 'On hold', value: d.hold || 0, hint: 'Parked for now' },
        { label: 'Rejected', value: d.reject || 0, hint: 'Not moving forward' },
      ]} />

      <HiringRequestsCard />

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        <Card title="Review queue" description="Completed interviews without a decision, newest first" className="xl:col-span-2" bodyClassName="p-0">
          {queue.length === 0 ? <EmptyState icon={Inbox} title="You're all caught up" description="New interviews appear here as soon as they finish." /> : (
            <ul className="divide-y divide-slate-100">
              {queue.map(iv => (
                <li key={iv.room_id}>
                  <Link to={`/manager/review/${iv.room_id}`} className="flex items-center gap-4 px-5 py-3.5 hover:bg-slate-50">
                    <div className="min-w-0 flex-1">
                      <p className="text-body font-medium text-slate-900 truncate">{iv.candidate_name}</p>
                      <p className="text-caption text-slate-600 truncate">{iv.role_title} · interviewed {relativeTime(iv.ended_at || iv.slot_iso)} · {iv.questions_answered || 0} answers</p>
                    </div>
                    <div className="hidden sm:flex items-center gap-2">
                      {iv.ai_recommendation ? <RecommendationBadge value={iv.ai_recommendation} /> : <span className="text-caption text-slate-500">Evaluating…</span>}
                      {iv.ai_score != null && <span className="text-body font-semibold tabular-nums text-slate-700 w-16 text-right">{iv.ai_score}<span className="font-normal text-slate-500">/100</span></span>}
                    </div>
                    <ArrowRight size={16} className="text-slate-500" />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <div className="space-y-6">
          <Card title="Your recent decisions" bodyClassName="p-0">
            {summary.recent_decisions.length === 0 ? <EmptyState title="No decisions yet" /> : (
              <ul className="divide-y divide-slate-100">
                {summary.recent_decisions.slice(0, 6).map(iv => (
                  <li key={iv.room_id}>
                    <Link to={`/manager/review/${iv.room_id}`} className="flex items-center gap-3 px-5 py-3 hover:bg-slate-50">
                      <div className="min-w-0 flex-1">
                        <p className="text-body font-medium text-slate-900 truncate">{iv.candidate_name}</p>
                        <p className="text-caption text-slate-600 truncate">{relativeTime(iv.decision.decided_at)}</p>
                      </div>
                      <DecisionBadge decision={iv.decision.decision} />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card title="Coming up" description="Interviews scheduled by recruiters" bodyClassName="p-0">
            {summary.upcoming.length === 0 ? <EmptyState icon={CalendarClock} title="No upcoming interviews" /> : (
              <ul className="divide-y divide-slate-100">
                {summary.upcoming.slice(0, 5).map(iv => (
                  <li key={iv.room_id} className="flex items-center gap-3 px-5 py-3">
                    <div className="min-w-0 flex-1">
                      <p className="text-body font-medium text-slate-900 truncate">{iv.candidate_name}</p>
                      <p className="text-caption text-slate-600 truncate">{formatDateTime(iv.slot_iso)}</p>
                    </div>
                    <StatusBadge status={iv.status} />
                    <ObserveLink iv={iv} />
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
