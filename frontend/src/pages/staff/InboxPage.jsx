import React, { useCallback, useEffect, useState } from 'react';
import { ArrowLeft, Inbox, MessageSquarePlus, CheckCircle2, RotateCcw, ArrowUpRight } from 'lucide-react';
import { api } from '../../lib/api';
import { Link } from '../../lib/router';
import { useAuth } from '../../lib/auth';
import { Card, PageHeader, Tabs, Loading, EmptyState, Notice, Pill, Spec, formatDateTime, relativeTime } from '../../components/ui';
import { Conversation, Composer, CopyLink, ThreadStatus, ContextDetails } from '../../components/messages';
import { TAGS, ROLE_LABEL, RATING_LABEL, RATING_TONE, MESSAGES_CHANGED, OPEN_FEEDBACK } from '../../lib/messages';
import { APP_STATUS } from '../../components/hiring';

/* The staff side of app/api/routes/messages.py, one layout for three boxes:
   Messages (/recruiter/messages): candidates and careers-site visitors. Recruiters and admins.
   Feedback (/admin/feedback): staff feedback, interview ratings and site problems. Admins.
   Your feedback (/feedback): what you sent with the Feedback button, and the replies. Everyone.
   The list is on the left and the open conversation on the right (one at a time on a phone). */

const BOXES = {
  candidate: {
    base: '/recruiter/messages', title: 'Messages',
    description: 'Questions, adjustment requests and problem reports from candidates and careers-site visitors. Messages are never used to assess anyone.',
    empty: ['Nothing here', 'New messages from candidates and visitors appear here.'],
  },
  feedback: {
    base: '/admin/feedback', title: 'Feedback',
    description: 'Problems and ideas from staff, how candidates rated their interviews, and problems candidates reported on the site.',
    empty: ['Nothing here', 'Staff feedback, interview ratings and site problems appear here.'],
  },
  mine: {
    base: '/feedback', title: 'Your feedback',
    description: 'What you sent with the Feedback button, and the admins’ replies.',
    empty: ['You haven’t sent any feedback', 'Use the Feedback button at the top of any page to report a problem or suggest something.'],
  },
};
const TABS = [['open', 'Needs reply'], ['waiting', 'Waiting on them'], ['closed', 'Resolved'], ['all', 'All']];
const SENDER = { visitor: 'Visitor', candidate: 'Candidate' };

// Kept while the app is open: the shell remounts the page on every address, including opening a thread.
const remembered = { candidate: 'open', feedback: 'open', mine: 'all' };
const lists = {};

const changed = () => window.dispatchEvent(new Event(MESSAGES_CHANGED));
const firstName = (name) => (name || '').split(' ')[0] || 'them';
const senderType = (from) => from?.type === 'staff' ? ROLE_LABEL[from.role] || 'Staff' : SENDER[from?.type] || '';

export function MessagesInbox({ threadId }) { return <InboxLayout box="candidate" threadId={threadId} />; }
export function FeedbackInbox({ threadId }) { return <InboxLayout box="feedback" threadId={threadId} />; }
export function MyFeedback({ threadId }) { return <InboxLayout box="mine" threadId={threadId} />; }

function InboxLayout({ box, threadId }) {
  const conf = BOXES[box];
  const [status, setStatus] = useState(remembered[box]);
  const [data, setData] = useState(() => lists[`${box}:${remembered[box]}`] || null);
  const [error, setError] = useState('');

  const load = useCallback(() => api(`/api/messages/threads?box=${box}&status=${status}`)
    .then(d => { lists[`${box}:${status}`] = d; setData(d); setError(''); })
    .catch(e => setError(e.message)), [box, status]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const t = setInterval(() => { if (document.visibilityState === 'visible') load(); }, 60000);
    window.addEventListener(MESSAGES_CHANGED, load);
    return () => { clearInterval(t); window.removeEventListener(MESSAGES_CHANGED, load); };
  }, [load]);
  const pick = (next) => {
    remembered[box] = next;
    setStatus(next);
    setData(d => lists[`${box}:${next}`] || (d && { ...d, threads: null }));      // keep the counts while it loads
  };

  return (
    <>
      <PageHeader title={conf.title} description={conf.description}
        actions={box === 'feedback' ? <RatingsSummary ratings={data?.ratings} />
          : box === 'mine' ? <button type="button" className="btn btn-primary" onClick={() => window.dispatchEvent(new Event(OPEN_FEEDBACK))}><MessageSquarePlus size={14} /> Send feedback</button>
          : null} />
      {box !== 'mine' && (
        <div className={threadId ? 'hidden xl:block' : ''}>
          <Tabs value={status} onChange={pick}
            tabs={TABS.map(([id, label]) => ({ id, label, count: data?.counts?.[id] ?? null }))} />
        </div>
      )}
      {error && <div className="mt-4"><Notice tone="error">{error}</Notice></div>}
      {/* Side by side on a wide screen; below that, the list or the open conversation. */}
      <div className={`grid xl:grid-cols-[minmax(300px,380px)_minmax(0,1fr)] gap-6 items-start ${box !== 'mine' ? 'mt-5' : ''}`}>
        <div className={threadId ? 'hidden xl:block' : ''}>
          {!data?.threads && !error && <Loading label="Loading conversations" />}
          {data?.threads && <ThreadList box={box} status={status} threads={data.threads} active={threadId} />}
        </div>
        <div className={threadId ? '' : 'hidden xl:block'}>
          {threadId ? <ThreadView key={threadId} id={threadId} box={box} />
            : <Card><EmptyState icon={Inbox} title="Choose a conversation" description="It opens here. Opening one marks it as read." /></Card>}
        </div>
      </div>
    </>
  );
}

function RatingsSummary({ ratings }) {
  if (!ratings) return null;
  return (
    <div className="card px-4 py-2.5 text-ui text-slate-700">
      {ratings.count
        ? <>Interview ratings, last {ratings.days} days: <span className="font-semibold text-slate-950">{ratings.average} / 5</span> from {ratings.count}</>
        : `No interview ratings in the last ${ratings.days} days`}
    </div>
  );
}

function ThreadList({ box, status, threads, active }) {
  const conf = BOXES[box];
  if (!threads.length) {
    return <div className="card"><EmptyState icon={Inbox} title={conf.empty[0]} description={conf.empty[1]} /></div>;
  }
  return (
    <ul className="card overflow-hidden divide-y divide-slate-900/[0.06]" aria-label="Conversations">
      {threads.map(t => {
        const on = t.id === active;
        const lastBy = t.last?.by === 'team' ? (box === 'mine' ? 'Reply: ' : 'Team: ') : box === 'mine' && t.last?.by === 'sender' ? 'You: ' : '';
        return (
          <li key={t.id}>
            <Link to={`${conf.base}/${t.id}`} aria-current={on ? 'page' : undefined}
              className={`relative block px-4 py-3.5 transition-colors ${on ? 'bg-slate-900/[0.045]' : 'hover:bg-slate-900/[0.025]'}`}>
              {on && <span className="absolute left-0 top-3 bottom-3 w-[2px] rounded-full bg-brand-500" aria-hidden="true" />}
              <div className="flex items-baseline justify-between gap-3">
                <p className={`min-w-0 truncate text-ui ${t.unread ? 'font-semibold text-slate-950' : 'font-medium text-slate-800'}`}>
                  {t.unread && <span className="inline-block w-1.5 h-1.5 mr-2 mb-px rounded-full bg-brand-500 align-middle" aria-hidden="true" />}
                  {t.unread && <span className="sr-only">Unread: </span>}
                  {box === 'mine' ? t.topic_label : t.from?.name}
                  {box !== 'mine' && senderType(t.from) && <span className="font-normal text-slate-500"> · {senderType(t.from)}</span>}
                </p>
                <span className="shrink-0 text-caption text-slate-500">{relativeTime(t.last?.at || t.created_at)}</span>
              </div>
              {box !== 'mine' && <p className="mt-0.5 truncate text-caption text-slate-600">{t.topic_label}{t.about?.job_title ? ` · ${t.about.job_title}` : ''}</p>}
              {t.last?.preview && <p className="mt-1 text-ui text-slate-700 line-clamp-2 break-words">{lastBy}{t.last.preview}</p>}
              <ThreadPills thread={t} side={box === 'mine' ? 'sender' : 'team'} showStatus={box === 'mine' || status === 'all'} className="mt-2" />
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

function ThreadPills({ thread, side, showStatus = true, className = '' }) {
  const tags = side === 'team' ? (thread.tags || []).filter(t => TAGS[t]) : [];
  if (!showStatus && !tags.length && !thread.rating) return null;
  return (
    <div className={`flex flex-wrap gap-1.5 ${className}`}>
      {showStatus && <ThreadStatus status={thread.status} side={side} />}
      {thread.rating > 0 && <Pill tone={RATING_TONE[thread.rating]}>Rated {RATING_LABEL[thread.rating].toLowerCase()} ({thread.rating} / 5)</Pill>}
      {tags.map(t => <Pill key={t} tone={TAGS[t][1]}>{TAGS[t][0]}</Pill>)}
    </div>
  );
}

function ThreadView({ id, box }) {
  const { user } = useAuth();
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  // Opening a conversation marks it as read; a reply can arrive while it is open.
  const load = useCallback((first = false) => api(`/api/messages/threads/${encodeURIComponent(id)}`)
    .then(d => { setData(d); setError(''); if (first) changed(); })
    .catch(e => setError(e.message)), [id]);
  useEffect(() => {
    load(true);
    const t = setInterval(() => { if (document.visibilityState === 'visible') load(); }, 60000);
    return () => clearInterval(t);
  }, [load]);

  const conf = BOXES[box];
  const back = <Link to={conf.base} className="xl:hidden inline-flex items-center gap-1.5 mb-4 text-ui font-medium text-slate-600 hover:text-slate-900"><ArrowLeft size={13} /> {conf.title}</Link>;
  if (error && !data) return <>{back}<Notice tone="error">{error}</Notice></>;
  if (!data) return <Card><Loading label="Opening the conversation" /></Card>;

  const { thread, side } = data;
  const team = side === 'team';
  const sender = thread.from || { name: thread.name };
  const first = firstName(sender.name);
  const send = async ({ text, internal }) => {
    const d = await api(`/api/messages/threads/${encodeURIComponent(id)}/messages`, { method: 'POST', body: { text, internal } });
    setData(d); changed();
  };
  const setStatus = async (status) => {
    setBusy(true);
    try { setData(await api(`/api/messages/threads/${encodeURIComponent(id)}/status`, { method: 'POST', body: { status } })); changed(); }
    catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  const replyGoes = !team ? 'The admins see this.'
    : thread.kind === 'feedback' ? `${first} sees your reply in Your feedback.`
    : `${first} sees your reply on their private page${thread.email_ready ? ' and by email' : ''}${thread.about?.room_id ? ', and on screen if they are in the interview' : ''}.`;

  return (
    <>
      {back}
      <section className="card" aria-label="Conversation">
        <header className="px-5 sm:px-6 pt-5 pb-4 border-b hairline">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <h2 className="display text-heading text-slate-950">{thread.topic_label}</h2>
              <p className="mt-1 text-ui text-slate-600">
                {team ? <>From <span className="font-medium text-slate-900">{sender.name}</span>{senderType(sender) ? `, ${senderType(sender).toLowerCase()}` : ''}</> : 'Sent'}
                {' · '}{formatDateTime(thread.created_at)}
              </p>
            </div>
            {team && (thread.status === 'closed'
              ? <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => setStatus('open')}><RotateCcw size={13} /> Reopen</button>
              : <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => setStatus('closed')}><CheckCircle2 size={13} /> Mark as resolved</button>)}
          </div>
          <ThreadPills thread={thread} side={side} className="mt-3" />
          {error && <div className="mt-3"><Notice tone="error">{error}</Notice></div>}
        </header>

        {team && <Facts thread={thread} user={user} />}

        <div className="px-5 sm:px-6 py-6">
          <Conversation messages={thread.messages} me={team ? 'team' : 'sender'} senderName={sender.name} />
        </div>

        <div className="px-5 sm:px-6 py-5 border-t hairline bg-slate-50/50">
          <p className="mb-3 text-caption text-slate-600">{replyGoes}</p>
          <Composer onSend={send} allowInternal={team} replyLabel={`Reply to ${first}`}
            placeholder={team ? `Write to ${first}` : 'Add more detail'}
            disabledReply={team && !thread.replyable ? 'Candidates can’t see replies to a rating, so add an internal note.' : ''} />
        </div>
      </section>
    </>
  );
}

/** Who wrote, what it is about, and where to go next. Team only. */
function Facts({ thread, user }) {
  const about = thread.about || {};
  const from = thread.from || {};
  const reviewer = user.role === 'admin' || user.role === 'hiring_manager';
  const rows = [
    from.email && ['Email', <a key="e" href={`mailto:${from.email}`} className="link">{from.email}</a>],
    about.job_title && ['Role', about.job_title],
    about.application_id && ['Application', <Link key="a" to={`/recruiter/applications/${about.application_id}`} className="link inline-flex items-center gap-1">Open the application <ArrowUpRight size={12} /></Link>],
    about.room_id && ['Interview', reviewer
      ? <Link key="r" to={`/manager/review/${about.room_id}`} className="link inline-flex items-center gap-1">Open the interview review <ArrowUpRight size={12} /></Link>
      : <a key="r" href={`/interview/${about.room_id}`} target="_blank" rel="noreferrer" className="link inline-flex items-center gap-1">Open the interview room <ArrowUpRight size={12} /></a>],
  ].filter(Boolean);
  const related = thread.related_applications || [];
  return (
    <div className="px-5 sm:px-6 py-4 border-b hairline bg-slate-50/50 space-y-4">
      {rows.length > 0 && <dl>{rows.map(([label, value]) => <Spec key={label} label={label}>{value}</Spec>)}</dl>}
      {related.length > 0 && (
        <div>
          <p className="text-ui text-slate-600">Applications from this email</p>
          <ul className="mt-1.5 space-y-1">
            {related.map(a => (
              <li key={a.id} className="text-ui">
                <Link to={`/recruiter/applications/${a.id}`} className="link text-slate-900">{a.job_title || 'Application'}</Link>
                <span className="text-slate-600"> · {(APP_STATUS[a.status] || [a.status])[0]}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {thread.link && (
        <div>
          <p className="text-ui text-slate-600">Their private page. Only they should have this link.</p>
          <div className="mt-1.5"><CopyLink path={thread.link} /></div>
        </div>
      )}
      {thread.context && Object.keys(thread.context).length > 0 && <ContextDetails context={thread.context} />}
    </div>
  );
}
