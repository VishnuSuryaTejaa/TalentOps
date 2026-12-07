import React, { useCallback, useEffect, useState } from 'react';
import { CalendarDays, CalendarClock, ClipboardCheck, MailWarning, UserX, Plus, UserPlus } from 'lucide-react';
import { api } from '../../lib/api';
import { useAuth } from '../../lib/auth';
import { Link, navigate } from '../../lib/router';
import { InkStrip, PageHeader, Card, StatusBadge, DecisionBadge, EmptyState, Loading, Notice, formatTime, formatDateTime, relativeTime } from '../../components/ui';
import { ScheduleModal, CopyLinkButton, ObserveLink, useInterviews } from '../../components/interviews';
import { PriorityBadge, MatchBadge } from '../../components/hiring';
import { ClipboardList, Inbox } from 'lucide-react';

function HiringWorkCard() {
  const [h, setH] = useState(null);
  useEffect(() => { api('/api/hiring/summary').then(setH).catch(() => setH(null)); }, []);
  if (!h) return null;
  return (
    <div className="grid grid-cols-1 xl:grid-cols-2 gap-6 mb-6">
      <Card title="Hiring requests from managers" description={`${h.open_requests.length} waiting · ${h.requests_in_progress} in progress`} bodyClassName="p-0"
        actions={<Link to="/recruiter/jobs" className="btn btn-ghost btn-sm">Open</Link>}>
        {h.open_requests.length === 0 ? <EmptyState icon={ClipboardList} title="No new requests" description="Requests from hiring managers show up here as tasks." /> : (
          <ul className="divide-y divide-slate-100">
            {h.open_requests.slice(0, 5).map(r => (
              <li key={r.id} className="flex items-center gap-3 px-5 py-3">
                <div className="flex-1 min-w-0"><p className="font-medium text-slate-900 truncate">{r.title}</p><p className="text-caption text-slate-600">From {r.requested_by.name} · {relativeTime(r.created_at)}</p></div>
                {r.priority !== 'normal' && <PriorityBadge priority={r.priority} />}
                <Link to="/recruiter/jobs" className="btn btn-secondary btn-sm">Start</Link>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="New applications" description={`${h.new_applications} to review · ${h.published_jobs} live job${h.published_jobs === 1 ? '' : 's'}`} bodyClassName="p-0"
        actions={<Link to="/recruiter/jobs?tab=applications" className="btn btn-ghost btn-sm">View all</Link>}>
        {h.recent_applications.length === 0 ? <EmptyState icon={Inbox} title="No applications yet" description="Publish a job to start receiving applications." /> : (
          <ul className="divide-y divide-slate-100">
            {h.recent_applications.map(a => (
              <li key={a.id}>
                <Link to={`/recruiter/applications/${a.id}`} className="flex items-center gap-3 px-5 py-3 hover:bg-slate-50">
                  <div className="flex-1 min-w-0"><p className="font-medium text-slate-900 truncate">{a.name}</p><p className="text-caption text-slate-600 truncate">{a.job?.title} · {relativeTime(a.created_at)}</p></div>
                  <MatchBadge screening={a.screening} />
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

export default function RecruiterOverview() {
  const { user } = useAuth();
  const [summary, setSummary] = useState(null);
  const [error, setError] = useState('');
  const [scheduling, setScheduling] = useState(false);
  const { interviews, email_configured: emailConfigured, reload } = useInterviews({ poll: 30000 });

  const load = useCallback(() => {
    api('/api/dashboard/summary').then(setSummary).catch(e => setError(e.message));
  }, []);
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, [load]);

  const attention = interviews.filter(i =>
    i.status === 'MISSED' || i.status === 'INTERRUPTED' ||
    ((i.status === 'SCHEDULED' || i.status === 'WAITING') && i.invite_status && i.invite_status !== 'sent'),
  ).slice(0, 6);

  if (error) return <Notice tone="error">{error}</Notice>;
  if (!summary) return <Loading />;
  const c = summary.counts;

  return (
    <>
      <PageHeader
        title={`Good ${new Date().getHours() < 12 ? 'morning' : new Date().getHours() < 18 ? 'afternoon' : 'evening'}, ${user.name.split(' ')[0]}`}
        description="Your recruiting pipeline at a glance."
        actions={<>
          <button type="button" className="btn btn-secondary" onClick={() => navigate('/recruiter/candidates?add=1')}><UserPlus size={16} /> Add candidate</button>
          <button type="button" className="btn btn-primary" onClick={() => setScheduling(true)}><Plus size={16} /> Schedule interview</button>
        </>}
      />

      {!emailConfigured && (
        <div className="mb-6"><Notice tone="warning">Email isn't set up on the server, so interview invitations aren't delivered. Copy each interview link and send it to the candidate yourself, or ask your admin to configure SMTP.</Notice></div>
      )}

      <InkStrip caption="Recruiting pipeline" items={[
        { label: 'Interviews today', value: c.today, hint: 'Scheduled for today', onClick: () => navigate('/recruiter/interviews') },
        { label: 'Upcoming', value: c.upcoming, hint: 'Interviews ahead', onClick: () => navigate('/recruiter/interviews') },
        { label: 'To schedule', value: c.unscheduled_candidates, hint: `${c.candidates} candidates in total`, onClick: () => navigate('/recruiter/candidates') },
        { label: 'With manager', value: c.awaiting_decision, hint: 'Awaiting a decision' },
      ]} />

      <HiringWorkCard />

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        <Card title="Today's interviews" description={new Date().toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' })} className="xl:col-span-2" bodyClassName="p-0">
          {summary.today.length === 0 ? (
            <EmptyState icon={CalendarDays} title="No interviews today" description={summary.upcoming.length ? `Next: ${summary.upcoming[0].candidate_name}, ${formatDateTime(summary.upcoming[0].slot_iso)}` : 'Schedule an interview to get started.'}
              action={<button type="button" className="btn btn-secondary btn-sm" onClick={() => setScheduling(true)}><Plus size={14} /> Schedule interview</button>} />
          ) : (
            <ul className="divide-y divide-slate-100">
              {summary.today.map(iv => (
                <li key={iv.room_id} className="flex items-center gap-4 px-5 py-3">
                  <div className="w-16 shrink-0 text-body font-semibold text-slate-900 tabular-nums">{formatTime(iv.slot_iso)}</div>
                  <div className="min-w-0 flex-1">
                    <p className="text-body font-medium text-slate-900 truncate">{iv.candidate_name}</p>
                    <p className="text-caption text-slate-600 truncate">{iv.role_title} · {iv.duration_minutes} min</p>
                  </div>
                  <StatusBadge status={iv.status} />
                  <CopyLinkButton url={iv.room_url} label="Link" />
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card title="Needs your attention" bodyClassName="p-0">
          {attention.length === 0 ? (
            <EmptyState icon={ClipboardCheck} title="All clear" description="No missed interviews or undelivered invitations." />
          ) : (
            <ul className="divide-y divide-slate-100">
              {attention.map(iv => (
                <li key={iv.room_id} className="px-5 py-3 flex items-start gap-3">
                  <span className={`mt-0.5 rounded-md p-1.5 ${iv.status === 'MISSED' ? 'bg-orange-50 text-orange-600' : 'bg-amber-50 text-amber-600'}`}>
                    {iv.status === 'MISSED' ? <UserX size={14} /> : <MailWarning size={14} />}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-body font-medium text-slate-900 truncate">{iv.candidate_name}</p>
                    <p className="text-caption text-slate-600">
                      {iv.status === 'MISSED' ? `Missed ${iv.slot_iso ? relativeTime(iv.slot_iso) : 'interview'} — reschedule or cancel`
                        : iv.status === 'INTERRUPTED' ? 'Session was interrupted — close or let them rejoin'
                        : 'Invitation not delivered — share the link'}
                    </p>
                  </div>
                </li>
              ))}
              <li className="px-5 py-2.5"><Link to="/recruiter/interviews" className="text-body font-medium text-brand-700 hover:text-brand-800">Manage interviews →</Link></li>
            </ul>
          )}
        </Card>

        <Card title="Upcoming" description="Next scheduled interviews" className="xl:col-span-2" bodyClassName="p-0">
          {summary.upcoming.length === 0 ? <EmptyState icon={CalendarClock} title="Nothing scheduled" /> : (
            <ul className="divide-y divide-slate-100">
              {summary.upcoming.slice(0, 6).map(iv => (
                <li key={iv.room_id} className="flex items-center gap-4 px-5 py-3">
                  <div className="min-w-0 flex-1">
                    <p className="text-body font-medium text-slate-900 truncate">{iv.candidate_name} <span className="font-normal text-slate-600">· {iv.role_title}</span></p>
                    <p className="text-caption text-slate-600">{formatDateTime(iv.slot_iso)} ({relativeTime(iv.slot_iso)})</p>
                  </div>
                  <StatusBadge status={iv.status} />
                  <ObserveLink iv={iv} />
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card title="Recent hiring decisions" description="Follow up with these candidates" bodyClassName="p-0">
          {summary.recent_decisions.length === 0 ? <EmptyState icon={ClipboardCheck} title="No decisions yet" description="Hiring managers' decisions appear here." /> : (
            <ul className="divide-y divide-slate-100">
              {summary.recent_decisions.slice(0, 6).map(iv => (
                <li key={iv.room_id} className="px-5 py-3 flex items-center gap-3">
                  <div className="min-w-0 flex-1">
                    <p className="text-body font-medium text-slate-900 truncate">{iv.candidate_name}</p>
                    <p className="text-caption text-slate-600 truncate">{iv.role_title} · by {iv.decision.decided_by_name}</p>
                  </div>
                  <DecisionBadge decision={iv.decision.decision} />
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <ScheduleModal open={scheduling} onClose={() => setScheduling(false)} onScheduled={() => { load(); reload(); }} />
    </>
  );
}
