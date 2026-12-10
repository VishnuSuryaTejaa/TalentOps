import React, { useEffect, useState } from 'react';
import { MessageSquarePlus, Check } from 'lucide-react';
import { api } from '../lib/api';
import { navigate } from '../lib/router';
import { Modal, Notice } from './ui';
import { MESSAGES_CHANGED, OPEN_FEEDBACK } from '../lib/messages';
import { technicalContext, describeContext } from '../lib/errorLog';

/* "Feedback" in the top bar of every staff page: report a problem with TalentOps, suggest something, or flag
   something the AI got wrong. It goes to the admins (app/api/routes/messages.py, POST /api/feedback); their
   replies appear in "Your feedback" (/feedback), and a dot on the button means there is one you haven't read.
   "Something is broken" asks the two questions of the GOV.UK problem form. */

const KINDS = [
  ['bug', 'Something is broken'],
  ['idea', 'An idea or request'],
  ['ai', 'The AI got something wrong'],
  ['other', 'Something else'],
];
const PROMPT = {
  idea: 'What would help, and what would it let you do?',
  ai: 'What did it get wrong? Name the page and the candidate or job, so we can find it.',
  other: 'Your feedback',
};

const BLANK = { kind: 'bug', doing: '', text: '', withDetails: true };

export default function FeedbackButton({ unread = 0 }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(BLANK);           // kept if the dialog is closed unsent
  useEffect(() => {
    const show = () => setOpen(true);
    window.addEventListener(OPEN_FEEDBACK, show);
    return () => window.removeEventListener(OPEN_FEEDBACK, show);
  }, []);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} aria-haspopup="dialog" className="relative btn btn-secondary btn-sm">
        <MessageSquarePlus size={14} /> Feedback
        {unread > 0 && <>
          <span className="absolute -top-1 -right-1 w-2.5 h-2.5 rounded-full bg-brand-500 ring-2 ring-paper" aria-hidden="true" />
          <span className="sr-only">, {unread === 1 ? 'a reply' : `${unread} replies`} you haven’t read</span>
        </>}
      </button>
      {open && <FeedbackDialog draft={draft} setDraft={setDraft} onClose={() => setOpen(false)} unread={unread} />}
    </>
  );
}

function FeedbackDialog({ draft, setDraft, onClose, unread }) {
  const { kind, doing, text, withDetails } = draft;
  const set = (key, value) => setDraft(d => ({ ...d, [key]: value }));
  const [details] = useState(() => technicalContext());      // the page the dialog was opened on
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [sent, setSent] = useState(null);

  const submit = async (e) => {
    e?.preventDefault();
    if (text.trim().length < 2) return setError(kind === 'bug' ? 'Tell us what went wrong.' : 'Write your feedback first.');
    setBusy(true); setError('');
    try {
      const d = await api('/api/feedback', {
        method: 'POST',
        body: { topic: kind, text: text.trim(), doing: kind === 'bug' ? doing.trim() : '', context: withDetails ? details : null },
      });
      setSent(d);
      setDraft(BLANK);
      window.dispatchEvent(new Event(MESSAGES_CHANGED));
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };
  const go = (to) => { onClose(); navigate(to); };

  return (
    <Modal open title={sent ? 'Thank you' : 'Send feedback'} onClose={onClose}
      footer={sent ? <>
        <button type="button" className="btn btn-secondary" onClick={onClose}>Close</button>
        <button type="button" className="btn btn-primary" onClick={() => go(`/feedback/${sent.thread_id}`)}>See it in Your feedback</button>
      </> : <>
        <button type="button" className="btn btn-secondary" onClick={onClose}>Cancel</button>
        <button type="submit" form="feedback-form" className="btn btn-primary" disabled={busy}>{busy ? 'Sending' : 'Send feedback'}</button>
      </>}>
      {sent ? (
        <p className="flex items-start gap-3 text-body text-slate-700">
          <Check size={18} className="mt-0.5 shrink-0 text-emerald-600" />
          The admins read all feedback. When one of them replies, a dot appears on the Feedback button and the reply is in Your feedback.
        </p>
      ) : (
        <form id="feedback-form" onSubmit={submit} className="space-y-5" noValidate>
          <fieldset>
            <legend className="label">What is it about?</legend>
            <div className="grid sm:grid-cols-2 gap-2">
              {KINDS.map(([id, label]) => (
                <label key={id} className={`flex items-center gap-2.5 rounded-[10px] border px-3 py-2.5 text-ui cursor-pointer transition-colors ${kind === id ? 'border-slate-900 bg-white text-slate-950' : 'border-slate-900/12 text-slate-700 hover:border-slate-900/30'}`}>
                  <input type="radio" name="feedback-kind" value={id} checked={kind === id} onChange={() => { set('kind', id); setError(''); }} />
                  {label}
                </label>
              ))}
            </div>
          </fieldset>
          {kind === 'bug' && (
            <div>
              <label htmlFor="fb-doing" className="label">What were you doing? <span className="font-normal text-slate-500">(optional)</span></label>
              <textarea id="fb-doing" rows={2} maxLength={2000} className="input" value={doing} onChange={e => set('doing', e.target.value)}
                placeholder="For example: scheduling an interview from an application" />
            </div>
          )}
          <div>
            <label htmlFor="fb-text" className="label">{kind === 'bug' ? 'What went wrong?' : PROMPT[kind]}</label>
            <textarea id="fb-text" rows={4} maxLength={4000} className="input" value={text} onChange={e => set('text', e.target.value)} />
          </div>
          {details && (
            <div className="rounded-[12px] border border-slate-900/10 bg-slate-50/60 px-4 py-3">
              <label className="flex items-start gap-3 text-ui text-slate-700 cursor-pointer">
                <input type="checkbox" className="mt-[3px] h-4 w-4" checked={withDetails} onChange={e => set('withDetails', e.target.checked)} />
                <span>Include technical details, so we can find the problem faster</span>
              </label>
              <dl className="mt-2 ml-7 grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5 text-caption text-slate-600">
                {describeContext(details).map(([k, v]) => <React.Fragment key={k}><dt>{k}</dt><dd className="text-slate-800 break-words">{v}</dd></React.Fragment>)}
              </dl>
            </div>
          )}
          {error && <Notice tone="error">{error}</Notice>}
          <p className="text-caption text-slate-600">
            It goes to the admins. Their replies appear in <button type="button" onClick={() => go('/feedback')} className="link text-slate-800">Your feedback</button>
            {unread > 0 ? `, where ${unread === 1 ? 'one is' : `${unread} are`} waiting for you.` : '.'}
          </p>
        </form>
      )}
    </Modal>
  );
}
