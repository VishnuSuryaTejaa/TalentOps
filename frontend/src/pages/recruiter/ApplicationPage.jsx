import React, { useCallback, useEffect, useState } from 'react';
import { ArrowLeft, Mail, CalendarPlus, Phone, MapPin, Link2, Globe, RefreshCw, Star, XCircle, MessageSquare, ArrowRight } from 'lucide-react';
import { api } from '../../lib/api';
import { Link } from '../../lib/router';
import { Card, Loading, Notice, Avatar, ScoreBar, formatDateTime, Modal, Pill } from '../../components/ui';
import { ScheduleModal } from '../../components/interviews';
import { AppStatusBadge, MatchBadge, EmailCandidateModal, SOURCE_LABEL, APP_STATUS } from '../../components/hiring';
import { ThreadStatus } from '../../components/messages';
import { TAGS } from '../../lib/messages';

/* Each requirement of the job post with the resume line that shows it (app/services/resume_screening.py).
   Screenings from before this existed have no `requirements` and show only the summary. */
const EVIDENCE = {
  strong: ['Shown with results', 'emerald'], used: ['Shown in their work', 'emerald'], listed: ['Only listed', 'amber'], none: ['Not shown', 'slate'],
};
const SETTLED_BY = { interview: 'Check in the interview', ask: 'Ask the candidate' };

function RequirementRows({ rows }) {
  return (
    <ul className="divide-y divide-slate-100 border-t border-slate-100">
      {rows.map(r => {
        const [label, tone] = EVIDENCE[r.level] || [SETTLED_BY[r.check] || 'Not checked', 'slate'];
        return (
          <li key={r.id} className="py-3">
            <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
              <p className="text-body font-medium text-slate-900 flex-1 min-w-[200px]">{r.text}</p>
              <Pill tone={tone}>{label}</Pill>
            </div>
            <p className="text-caption text-slate-600">{r.must_have ? 'Must-have' : 'Preferred'}{r.years && r.years_found != null ? ` · ${r.years} years asked for, ${r.years_found} years of work in total on the resume` : ''}</p>
            {(r.quotes || []).map((q, i) => <p key={i} className="mt-1 text-body text-slate-700">“{q}”</p>)}
          </li>
        );
      })}
    </ul>
  );
}

/* The candidate's conversation with the hiring team (app/api/routes/messages.py). They write from the private
   link on their confirmation; there is nothing to open until they have. */
function MessagesCard({ thread }) {
  if (thread === undefined) return null;
  return (
    <Card title={<>Messages{thread?.message_count > 0 && <span className="count ml-2 align-middle">{thread.message_count}</span>}</>}
      description={thread ? null : 'The candidate can write to you from the private link on their confirmation.'}>
      {thread ? (
        <>
          <div className="flex flex-wrap items-center gap-1.5">
            <ThreadStatus status={thread.status} />
            {(thread.tags || []).filter(t => TAGS[t]).map(t => <Pill key={t} tone={TAGS[t][1]}>{TAGS[t][0]}</Pill>)}
          </div>
          {thread.last?.preview && (
            <p className="mt-3 text-ui text-slate-700 line-clamp-3 break-words">
              <span className="font-medium text-slate-900">{thread.last.by === 'team' ? 'You' : 'Candidate'}:</span> {thread.last.preview}
            </p>
          )}
          {thread.last?.at && <p className="mt-1 text-caption text-slate-500">{formatDateTime(thread.last.at)}</p>}
          <Link to={`/recruiter/messages/${thread.id}`} className="btn btn-secondary btn-sm mt-4">Open the conversation <ArrowRight size={13} /></Link>
        </>
      ) : <p className="text-body text-slate-600">No messages yet.</p>}
    </Card>
  );
}

function StatusModal({ open, onClose, app, target, onDone }) {
  const [notify, setNotify] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { if (open) { setNotify(['rejected', 'shortlisted'].includes(target)); setError(''); } }, [open, target]);
  const canNotify = ['rejected', 'shortlisted'].includes(target);
  const submit = async () => {
    setBusy(true);
    try { const d = await api(`/api/applications/${app.id}`, { method: 'PATCH', body: { status: target, notify: canNotify && notify } }); onDone(d); onClose(); }
    catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  return (
    <Modal open={open} onClose={onClose} title={`Mark as ${APP_STATUS[target]?.[0].toLowerCase()}`}
      footer={<><button type="button" className="btn btn-secondary" onClick={onClose}>Cancel</button><button type="button" className={`btn ${target === 'rejected' ? 'btn-danger' : 'btn-primary'}`} onClick={submit} disabled={busy}>{busy ? 'Saving…' : 'Confirm'}</button></>}>
      <p className="text-body text-slate-600">{app.name}'s application for {app.job?.title} will be marked <span className="font-medium">{APP_STATUS[target]?.[0]}</span>.</p>
      {canNotify && (
        <label className="mt-4 flex items-start gap-2.5 text-body text-slate-700">
          <input type="checkbox" className="mt-0.5 h-4 w-4 rounded border-slate-300 text-brand-600" checked={notify} onChange={e => setNotify(e.target.checked)} />
          <span>Email {app.name.split(' ')[0]} {target === 'rejected' ? 'a polite rejection' : 'that they\'ve been shortlisted'}</span>
        </label>
      )}
      {error && <div className="mt-3"><Notice tone="error">{error}</Notice></div>}
    </Modal>
  );
}

export default function ApplicationPage({ appId }) {
  const [app, setApp] = useState(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState(null);
  const [statusTarget, setStatusTarget] = useState('');
  const [emailOpen, setEmailOpen] = useState(false);
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [job, setJob] = useState(null);
  const [screening, setScreening] = useState(false);
  const [showResume, setShowResume] = useState(false);

  const load = useCallback(() => api(`/api/applications/${appId}`).then(d => {
    setApp(d.application);
    if (d.application.job?.id) api(`/api/jobs/${d.application.job.id}`).then(j => setJob(j.job)).catch(() => {});
  }).catch(e => setError(e.message)), [appId]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!['pending', 'running'].includes(app?.screening?.status)) return undefined;
    const t = setTimeout(load, 3000);
    return () => clearTimeout(t);
  }, [app, load]);

  const rescreen = async () => {
    setScreening(true);
    try { const d = await api(`/api/applications/${appId}/screen`, { method: 'POST' }); setApp(a => ({ ...a, ...d.application })); }
    catch (e) { setError(e.message); } finally { setScreening(false); }
  };

  if (!app) return error ? <Notice tone="error">{error}</Notice> : <Loading />;
  const s = app.screening || {};
  const closed = ['rejected', 'hired', 'withdrawn'].includes(app.status);

  return (
    <>
      <Link to={app.job ? `/recruiter/jobs/${app.job.id}` : '/recruiter/jobs?tab=applications'} className="inline-flex items-center gap-1.5 text-body text-slate-600 hover:text-slate-800 mb-3"><ArrowLeft size={14} /> {app.job?.title || 'Applications'}</Link>
      <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between mb-5">
        <div className="flex items-start gap-3 min-w-0">
          <Avatar name={app.name} />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2"><h1 className="display text-page sm:text-page-lg text-slate-950">{app.name}</h1><AppStatusBadge status={app.status} /></div>
            <p className="text-body text-slate-600">Applied for {app.job?.title} · {formatDateTime(app.created_at)} · via {SOURCE_LABEL[app.source] || app.source}</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn btn-secondary" onClick={() => setEmailOpen(true)}><Mail size={16} /> Email</button>
          {!closed && <>
            {!['shortlisted', 'interviewing', 'offer'].includes(app.status) && <button type="button" className="btn btn-secondary" onClick={() => setStatusTarget('shortlisted')}><Star size={16} /> Shortlist</button>}
            <button type="button" className="btn btn-primary" onClick={() => setScheduleOpen(true)}><CalendarPlus size={16} /> Schedule AI interview</button>
            <button type="button" className="btn btn-danger" onClick={() => setStatusTarget('rejected')}><XCircle size={16} /> Reject</button>
          </>}
        </div>
      </div>
      {error && <div className="mb-4"><Notice tone="error" onClose={() => setError('')}>{error}</Notice></div>}
      {notice && <div className="mb-4"><Notice tone={notice.tone} onClose={() => setNotice(null)}>{notice.text}</Notice></div>}

      <div className="grid lg:grid-cols-[1fr_320px] gap-5 items-start">
        <div className="space-y-5">
          <Card title="AI screening" description="How well the resume matches this job post. A starting point for your review, not a decision."
            actions={<button type="button" className="btn btn-ghost btn-sm" onClick={rescreen} disabled={screening || ['pending', 'running'].includes(s.status)}><RefreshCw size={14} className={screening ? 'animate-spin' : ''} /> Re-run</button>}>
            {s.status === 'done' ? (
              <div className="space-y-4">
                <div className="flex items-center gap-4"><span className="stat text-display-s text-slate-950">{s.score}<span className="text-title font-normal text-slate-500">/100</span></span><div className="flex-1"><ScoreBar value={s.score} /></div><MatchBadge screening={s} /></div>
                {s.summary && <p className="text-body text-slate-700">{s.summary}</p>}
                {s.checks?.length > 0 && <Notice tone="warning"><ul className="space-y-1">{s.checks.map((c, i) => <li key={i}>{c}</li>)}</ul></Notice>}
                {s.requirements?.length > 0 ? <RequirementRows rows={s.requirements} /> : (
                  <div className="grid sm:grid-cols-2 gap-4">
                    <div><p className="eyebrow text-emerald-700 mb-1.5">Strengths</p><ul className="text-body text-slate-700 space-y-1 list-disc pl-4">{(s.strengths || []).map((x, i) => <li key={i}>{x}</li>)}</ul></div>
                    <div><p className="eyebrow text-amber-700 mb-1.5">Gaps</p><ul className="text-body text-slate-700 space-y-1 list-disc pl-4">{(s.gaps || []).map((x, i) => <li key={i}>{x}</li>)}</ul></div>
                  </div>
                )}
              </div>
            ) : s.status === 'failed' ? <p className="text-body text-slate-600">Screening couldn't run ({s.error || 'assistant unavailable'}). Try re-running it.</p>
              : <p className="text-body text-slate-600">Screening the resume against the job post…</p>}
          </Card>

          {app.cover_letter && <Card title="Note from the candidate"><p className="text-body text-slate-700 whitespace-pre-line">{app.cover_letter}</p></Card>}

          <Card title="Resume" actions={<button type="button" className="btn btn-ghost btn-sm" onClick={() => setShowResume(v => !v)}>{showResume ? 'Hide full text' : 'Show full text'}</button>}>
            {app.candidate?.summary && <p className="text-body text-slate-700 mb-3">{app.candidate.summary}</p>}
            {app.candidate?.skills?.length > 0 && <div className="flex flex-wrap gap-1.5 mb-3">{app.candidate.skills.slice(0, 24).map(sk => <span key={sk} className="badge bg-slate-100 text-slate-700">{sk}</span>)}</div>}
            {(app.candidate?.experience || []).slice(0, 5).map((e, i) => (
              <div key={i} className="text-body py-1.5 border-t border-slate-100 first:border-0"><span className="font-medium text-slate-900">{e.title || e.role}</span>{e.company && <span className="text-slate-600"> · {e.company}</span>}{(e.duration || e.dates) && <span className="text-slate-500"> · {e.duration || e.dates}</span>}</div>
            ))}
            {showResume && <pre className="mt-3 max-h-[480px] overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-caption text-slate-700 font-[inherit]">{app.candidate?.resume_text || 'No text extracted.'}</pre>}
          </Card>
        </div>

        <div className="space-y-5">
          <Card title="Contact">
            <ul className="text-body space-y-2 text-slate-700">
              <li className="flex items-center gap-2"><Mail size={14} className="text-slate-500" /><a href={`mailto:${app.email}`} className="truncate hover:text-brand-700">{app.email}</a></li>
              {app.phone && <li className="flex items-center gap-2"><Phone size={14} className="text-slate-500" />{app.phone}</li>}
              {app.location && <li className="flex items-center gap-2"><MapPin size={14} className="text-slate-500" />{app.location}</li>}
              {app.linkedin_url && <li className="flex items-center gap-2"><Link2 size={14} className="text-slate-500" /><a href={app.linkedin_url} target="_blank" rel="noreferrer noopener" className="truncate text-brand-700">LinkedIn profile</a></li>}
              {app.portfolio_url && <li className="flex items-center gap-2"><Globe size={14} className="text-slate-500" /><a href={app.portfolio_url} target="_blank" rel="noreferrer noopener" className="truncate text-brand-700">Portfolio</a></li>}
            </ul>
          </Card>
          <MessagesCard thread={app.thread} />
          {app.interviews?.length > 0 && (
            <Card title="Interviews">
              <ul className="text-body space-y-2">{app.interviews.map(iv => <li key={iv.room_id} className="flex justify-between gap-2"><span className="text-slate-700">{formatDateTime(iv.slot_iso)}</span><Link to="/recruiter/interviews" className="text-brand-700">View</Link></li>)}</ul>
            </Card>
          )}
          <Card title="Emails" description="Everything sent to the candidate about this application.">
            {(app.communications || []).length === 0 ? <p className="text-body text-slate-600">No emails yet.</p> : (
              <ul className="space-y-2.5">
                {[...app.communications].reverse().map((c, i) => (
                  <li key={i} className="text-body">
                    <p className="text-slate-800 flex items-start gap-1.5"><MessageSquare size={13} className="mt-1 text-slate-500 shrink-0" />{c.subject}</p>
                    <p className="text-caption text-slate-500 pl-5">{formatDateTime(c.at)} · {c.status === 'sent' ? 'Delivered' : c.status === 'not_configured' ? 'Not sent (no SMTP)' : c.status === 'delivery_error' ? 'Failed' : c.status}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <Card title="History">
            <ol className="text-body space-y-1.5">{(app.history || []).map((h, i) => <li key={i} className="flex justify-between gap-2"><AppStatusBadge status={h.status} /><span className="text-caption text-slate-500">{formatDateTime(h.at)}</span></li>)}</ol>
          </Card>
        </div>
      </div>

      <StatusModal open={!!statusTarget} target={statusTarget} app={app} onClose={() => setStatusTarget('')}
        onDone={(d) => { setApp(a => ({ ...a, ...d.application })); if (d.email?.status && d.email.status !== 'skipped') setNotice({ tone: d.email.status === 'sent' ? 'success' : 'warning', text: d.email.status === 'sent' ? 'Status updated and candidate emailed.' : 'Status updated. The email was logged but not delivered (SMTP not set up).' }); load(); }} />
      <EmailCandidateModal open={emailOpen} onClose={() => setEmailOpen(false)} candidateId={app.candidate_id} applicationId={app.id} name={app.name} email={app.email} onSent={load} />
      <ScheduleModal open={scheduleOpen} onClose={() => { setScheduleOpen(false); load(); }} candidateId={app.candidate_id}
        roleTitle={app.job?.title || ''} jobDescription={job ? [job.description, job.requirements].filter(Boolean).join('\n\n') : ''} applicationId={app.id} jobId={app.job?.id || ''} />
    </>
  );
}
