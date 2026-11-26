import React, { useEffect, useState } from 'react';
import { Sparkles, Send } from 'lucide-react';
import { api } from '../lib/api';
import { Modal, Notice, Pill } from './ui';

/* Shared pieces for hiring requests, job posts and applications. */

const REQ = { open: ['New request', 'amber'], in_progress: ['In progress', 'sky'], posted: ['Job posted', 'brand'], filled: ['Filled', 'emerald'], cancelled: ['Cancelled', 'slate'] };
export const RequestStatusBadge = ({ status }) => { const [l, t] = REQ[status] || [status, 'slate']; return <Pill tone={t}>{l}</Pill>; };

const JOB = { draft: ['Draft', 'slate'], published: ['Live', 'emerald'], closed: ['Closed', 'rose'] };
export const JobStatusBadge = ({ status }) => { const [l, t] = JOB[status] || [status, 'slate']; return <Pill tone={t}>{l}</Pill>; };

export const APP_STATUS = {
  new: ['New', 'sky'], reviewing: ['Reviewing', 'slate'], shortlisted: ['Shortlisted', 'brand'], interviewing: ['Interviewing', 'violet'],
  offer: ['Offer', 'amber'], hired: ['Hired', 'emerald'], rejected: ['Rejected', 'rose'], withdrawn: ['Withdrawn', 'slate'],
};
export const AppStatusBadge = ({ status }) => { const [l, t] = APP_STATUS[status] || [status, 'slate']; return <Pill tone={t}>{l}</Pill>; };

const PRIORITY = { low: ['Low', 'slate'], normal: ['Normal', 'slate'], high: ['High', 'amber'], urgent: ['Urgent', 'rose'] };
export const PriorityBadge = ({ priority }) => { const [l, t] = PRIORITY[priority] || [priority, 'slate']; return <Pill tone={t}>{l}</Pill>; };

const MATCH = { strong_match: ['Strong match', 'emerald'], match: ['Match', 'brand'], weak_match: ['Weak match', 'amber'], not_a_match: ['Not a match', 'rose'] };
export function MatchBadge({ screening }) {
  if (!screening || screening.status === 'pending' || screening.status === 'running') return <span className="inline-flex items-center gap-2 font-mono text-[10.5px] uppercase tracking-[0.08em] text-signal-500"><span className="w-1.5 h-1.5 bg-signal-500 animate-blink" />Screening</span>;
  if (screening.status === 'failed') return <span className="text-xs text-slate-400">Not screened</span>;
  const [l, t] = MATCH[screening.recommendation] || ['Screened', 'slate'];
  return <span className="inline-flex items-center gap-2"><Pill tone={t}>{l}</Pill><span className="font-mono text-[11px] tabular-nums text-slate-500">{screening.score}</span></span>;
}

export const SOURCE_LABEL = { direct: 'Careers site', linkedin: 'LinkedIn', naukri: 'Naukri', indeed: 'Indeed', webhook: 'Job board' };

/** Recruiter tells the agent what to say; the agent drafts; the recruiter edits and sends. */
export function EmailCandidateModal({ open, onClose, candidateId, applicationId, name, email, onSent }) {
  const [instructions, setInstructions] = useState('');
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [sent, setSent] = useState(null);

  useEffect(() => { if (open) { setInstructions(''); setDraft(null); setError(''); setSent(null); } }, [open]);

  const write = async () => {
    if (instructions.trim().length < 3) return setError('Tell the assistant what the email should say.');
    setBusy('draft'); setError('');
    try {
      const d = await api(`/api/candidates/${encodeURIComponent(candidateId)}/email/draft`, { method: 'POST', body: { instructions, application_id: applicationId || null } });
      setDraft({ subject: d.subject, body: d.body });
    } catch (e) { setError(e.message); } finally { setBusy(''); }
  };
  const send = async () => {
    if (!draft?.subject?.trim() || !draft?.body?.trim()) return setError('Add a subject and message.');
    setBusy('send'); setError('');
    try {
      const d = await api(`/api/candidates/${encodeURIComponent(candidateId)}/email/send`, { method: 'POST', body: { ...draft, application_id: applicationId || null } });
      setSent(d.email); onSent?.(d.email);
    } catch (e) { setError(e.message); } finally { setBusy(''); }
  };

  const footer = sent
    ? <button type="button" className="btn btn-primary" onClick={onClose}>Done</button>
    : draft
      ? <><button type="button" className="btn btn-secondary" onClick={() => setDraft(null)}>Back</button><button type="button" className="btn btn-primary" onClick={send} disabled={!!busy}><Send size={15} />{busy === 'send' ? 'Sending…' : 'Send email'}</button></>
      : <><button type="button" className="btn btn-secondary" onClick={() => setDraft({ subject: '', body: '' })}>Write it myself</button><button type="button" className="btn btn-primary" onClick={write} disabled={!!busy}><Sparkles size={15} />{busy === 'draft' ? 'Writing…' : 'Draft email'}</button></>;

  return (
    <Modal open={open} onClose={onClose} title={`Email ${name || 'candidate'}`} footer={footer} wide>
      <p className="text-sm text-slate-500 mb-4">To <span className="font-medium text-slate-800">{email}</span></p>
      {sent ? (
        <Notice tone={sent.status === 'sent' ? 'success' : sent.status === 'not_configured' ? 'warning' : 'error'}>
          {sent.status === 'sent' ? 'Email sent.' : sent.status === 'not_configured' ? 'Saved to the email log, but not delivered: outgoing email (SMTP) isn\'t set up yet.' : `Delivery failed: ${sent.error || 'unknown error'}`}
        </Notice>
      ) : draft ? (
        <div className="space-y-3">
          <div><label className="label" htmlFor="em-sub">Subject</label><input id="em-sub" className="input" value={draft.subject} onChange={e => setDraft(d => ({ ...d, subject: e.target.value }))} /></div>
          <div><label className="label" htmlFor="em-body">Message</label><textarea id="em-body" rows={12} className="input font-[inherit]" value={draft.body} onChange={e => setDraft(d => ({ ...d, body: e.target.value }))} /></div>
          <p className="text-xs text-slate-500">Review before sending. The candidate will see exactly this.</p>
        </div>
      ) : (
        <div>
          <label className="label" htmlFor="em-ins">What should the email say?</label>
          <textarea id="em-ins" rows={4} className="input" value={instructions} onChange={e => setInstructions(e.target.value)}
            placeholder="e.g. Ask if they can share two references by Friday, and mention we loved their payments project." />
          <div className="mt-2 flex flex-wrap gap-1.5">
            {['Ask for their notice period and salary expectations', 'Request a portfolio or work samples', 'Let them know we need another week to decide', 'Invite them to a follow-up call with the team lead'].map(s => (
              <button key={s} type="button" className="chip normal-case tracking-normal font-sans text-[12px]" onClick={() => setInstructions(s)}>{s}</button>
            ))}
          </div>
        </div>
      )}
      {error && <div className="mt-3"><Notice tone="error">{error}</Notice></div>}
    </Modal>
  );
}
