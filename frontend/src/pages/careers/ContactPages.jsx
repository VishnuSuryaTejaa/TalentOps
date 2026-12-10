import React, { useCallback, useEffect, useState } from 'react';
import { ArrowRight, ArrowLeft, Mail, ShieldCheck } from 'lucide-react';
import { api } from '../../lib/api';
import { Link } from '../../lib/router';
import { Notice, Modal, formatDateTime } from '../../components/ui';
import { Conversation, Composer, CopyLink, ThreadStatus } from '../../components/messages';
import { technicalContext, describeContext } from '../../lib/errorLog';
import { PublicNav, Footer, Field } from './CareersPages';

/* The careers site's two-way channel (app/api/routes/messages.py): the contact form, and the private
   page where a candidate reads the hiring team's replies, writes back, and can withdraw an application. */

const TOPICS = [
  ['question', 'A question about a role or how we hire'],
  ['application', 'My application'],
  ['interview', 'My interview', 'Changing the time, the link or the format.'],
  ['adjustment', 'An adjustment for my application or interview', 'For example extra time, typing instead of speaking, or a different format. You don’t have to explain why, only what would help.'],
  ['technical', 'Something on the site isn’t working'],
  ['concern', 'A concern or complaint'],
  ['other', 'Something else'],
];

function useCompany() {
  const [company, setCompany] = useState('');
  useEffect(() => { api('/api/public/site').then(d => setCompany(d.company_name)).catch(() => {}); }, []);
  return company;
}

function Shell({ company, children }) {
  return (
    <div className="bg-paper min-h-screen flex flex-col">
      <PublicNav company={company} tone="light" />
      <main className="flex-1 pt-28 pb-20">{children}</main>
      <Footer company={company} />
    </div>
  );
}

export function ContactPage() {
  const params = new URLSearchParams(window.location.search);
  const company = useCompany();
  const [jobs, setJobs] = useState([]);
  const [form, setForm] = useState(() => ({
    name: '', email: '', text: '', website: '',
    topic: TOPICS.some(([id]) => id === params.get('topic')) ? params.get('topic') : 'question',
    job_slug: params.get('job') || '',
  }));
  const [withDetails, setWithDetails] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [sent, setSent] = useState(null);
  useEffect(() => { api('/api/public/jobs').then(d => setJobs(d.jobs || [])).catch(() => {}); }, []);
  useEffect(() => { document.title = company ? `Contact · ${company}` : 'Contact'; }, [company]);
  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.value }));
  const topic = TOPICS.find(([id]) => id === form.topic);
  const details = form.topic === 'technical' ? technicalContext() : null;

  const submit = async (e) => {
    e.preventDefault();
    setError('');
    if (form.name.trim().length < 2) return setError('Enter your name.');
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email.trim())) return setError('Enter a valid email address, so we can reply.');
    if (form.text.trim().length < 2) return setError('Write your message.');
    setBusy(true);
    try {
      setSent(await api('/api/public/contact', { method: 'POST', body: { ...form, context: details && withDetails ? details : null } }));
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };

  return (
    <Shell company={company}>
      <div className="max-w-[1440px] mx-auto px-5 sm:px-8 grid lg:grid-cols-[400px_1fr] gap-14">
        <div>
          <Link to="/careers" className="inline-flex items-center gap-2 text-ui font-medium text-slate-600 hover:text-slate-900"><ArrowLeft size={13} /> Careers</Link>
          <p className="eyebrow mt-10">Contact</p>
          <h1 className="display text-display-s sm:text-display-m mt-4 text-slate-950">Write to the<br /><span className="text-slate-500">hiring team</span></h1>
          <p className="mt-5 text-body leading-relaxed text-slate-600 max-w-sm">
            A question about a role, an adjustment you need, a problem with this site: tell us here. A person reads every message.
          </p>
          <ul className="mt-8 space-y-3 text-ui text-slate-600 max-w-sm">
            <li className="flex gap-2.5"><ShieldCheck size={15} className="mt-0.5 shrink-0 text-brand-600" />Only the hiring team reads it. It is never used to assess an application.</li>
            <li className="flex gap-2.5"><Mail size={15} className="mt-0.5 shrink-0 text-brand-600" />You get a private page for the conversation, where our reply appears.</li>
          </ul>
        </div>

        <div className="max-w-[760px]">
          {sent ? (
            <div className="card p-6 sm:p-8 animate-fade-up">
              <p className="eyebrow">Message sent</p>
              <h2 className="display text-page-lg mt-3 text-slate-950">Thank you. We’ll reply soon.</h2>
              {sent.link ? (
                <>
                  <p className="mt-4 text-body text-slate-600">Our reply will appear on your private page for this conversation. Keep the link: anyone who has it can open the page.</p>
                  <div className="mt-5"><CopyLink path={sent.link} /></div>
                  <p className="mt-3 text-ui text-slate-600">{sent.email_status === 'sent' ? 'We’ve also emailed you this link.' : 'Bookmark it or copy it now, so you can come back to it.'}</p>
                  <Link to={sent.link} className="btn btn-primary mt-6">Open the conversation <ArrowRight size={14} /></Link>
                </>
              ) : <p className="mt-4 text-body text-slate-600">We’ve received your message.</p>}
            </div>
          ) : (
            <form onSubmit={submit} className="grid sm:grid-cols-2 gap-x-6 gap-y-5" noValidate>
              <Field id="c-name" label="Your name"><input id="c-name" className="input h-11" autoComplete="name" value={form.name} onChange={set('name')} /></Field>
              <Field id="c-email" label="Email"><input id="c-email" type="email" className="input h-11" autoComplete="email" value={form.email} onChange={set('email')} /></Field>
              <fieldset className="sm:col-span-2">
                <legend className="label">What is it about?</legend>
                <div className="grid sm:grid-cols-2 gap-2">
                  {TOPICS.map(([id, label]) => (
                    <label key={id} className={`flex items-start gap-3 rounded-[10px] border px-3.5 py-2.5 text-ui cursor-pointer transition-colors ${form.topic === id ? 'border-slate-900 bg-white text-slate-950' : 'border-slate-900/12 bg-white/60 text-slate-700 hover:border-slate-900/30'}`}>
                      <input type="radio" name="topic" value={id} checked={form.topic === id} onChange={set('topic')} className="mt-[3px]" />
                      <span>{label}</span>
                    </label>
                  ))}
                </div>
                {topic?.[2] && <p className="mt-2.5 text-ui text-slate-600">{topic[2]}</p>}
              </fieldset>
              {jobs.length > 0 && (
                <div className="sm:col-span-2">
                  <Field id="c-job" label="Which role?" optional>
                    <select id="c-job" className="input h-11" value={form.job_slug} onChange={set('job_slug')}>
                      <option value="">Not about a particular role</option>
                      {jobs.map(j => <option key={j.slug} value={j.slug}>{j.title}{j.location ? ` · ${j.location}` : ''}</option>)}
                    </select>
                  </Field>
                </div>
              )}
              <div className="sm:col-span-2">
                <Field id="c-text" label={form.topic === 'technical' ? 'What were you doing, and what went wrong?' : 'Your message'}>
                  <textarea id="c-text" rows={6} maxLength={4000} className="input" value={form.text} onChange={set('text')} />
                </Field>
              </div>
              {details && (
                <div className="sm:col-span-2 rounded-[12px] border border-slate-900/10 bg-white/60 px-4 py-3">
                  <label className="flex items-start gap-3 text-ui text-slate-700 cursor-pointer">
                    <input type="checkbox" className="mt-[3px] h-4 w-4" checked={withDetails} onChange={e => setWithDetails(e.target.checked)} />
                    <span>Include technical details, so we can find the problem faster</span>
                  </label>
                  <dl className="mt-2 ml-7 grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5 text-caption text-slate-600">
                    {describeContext(details).map(([k, v]) => <React.Fragment key={k}><dt>{k}</dt><dd className="text-slate-800 break-words">{v}</dd></React.Fragment>)}
                  </dl>
                </div>
              )}
              <div className="hidden" aria-hidden="true"><label>Website<input tabIndex={-1} autoComplete="off" value={form.website} onChange={set('website')} /></label></div>
              {error && <div className="sm:col-span-2"><Notice tone="error">{error}</Notice></div>}
              <div className="sm:col-span-2 flex flex-wrap items-center justify-between gap-4 pt-1">
                <span className="text-caption text-slate-500">No account needed</span>
                <button type="submit" disabled={busy} className="cta cta-dark disabled:opacity-60">
                  <span>{busy ? 'Sending' : 'Send message'}</span><span>{busy ? <span className="w-2 h-2 bg-white animate-blink" /> : <ArrowRight size={16} />}</span>
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </Shell>
  );
}

export function PublicThreadPage({ token }) {
  const company = useCompany();
  const [thread, setThread] = useState(null);
  const [error, setError] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const [withdrawError, setWithdrawError] = useState('');

  const load = useCallback(() => api(`/api/public/threads/${encodeURIComponent(token)}`)
    .then(d => { setThread(d.thread); setError(''); }).catch(e => setError(e.message)), [token]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {                         // a reply can arrive while the page is open
    const t = setInterval(() => { if (document.visibilityState === 'visible') load(); }, 60000);
    return () => clearInterval(t);
  }, [load]);
  useEffect(() => { document.title = company ? `Your conversation · ${company}` : 'Your conversation'; }, [company]);

  const send = async ({ text }) => {
    const d = await api(`/api/public/threads/${encodeURIComponent(token)}/messages`, { method: 'POST', body: { text } });
    setThread(d.thread);
  };
  const withdraw = async () => {
    setWithdrawing(true); setWithdrawError('');
    try {
      const d = await api(`/api/public/threads/${encodeURIComponent(token)}/withdraw`, { method: 'POST' });
      setThread(d.thread); setConfirming(false);
    } catch (e) { setWithdrawError(e.message); } finally { setWithdrawing(false); }
  };

  const app = thread?.application;
  return (
    <Shell company={company}>
      <div className="max-w-[860px] mx-auto px-5 sm:px-8">
        {error && !thread && (
          <div className="text-center py-16">
            <p className="eyebrow">Link not recognised</p>
            <h1 className="display text-display-s mt-4 text-slate-950">We can’t open this conversation.</h1>
            <p className="mt-3 text-body text-slate-600">{error}</p>
            <Link to="/contact" className="btn btn-primary mt-8">Write to the hiring team</Link>
          </div>
        )}
        {!thread && !error && <div className="pt-20 eyebrow text-center">Loading your conversation</div>}
        {thread && (
          <>
            <p className="eyebrow">Private conversation</p>
            <h1 className="display text-page-lg sm:text-display-s mt-3 text-slate-950">{app ? `Your application${thread.job_title ? `: ${thread.job_title}` : ''}` : thread.topic_label}</h1>
            <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-ui text-slate-600">
              <ThreadStatus status={thread.status} side="sender" />
              {app ? <span>Applied {formatDateTime(app.applied_at, { weekday: undefined, hour: undefined, minute: undefined })}</span>
                : thread.job_title && <span>About {thread.job_title}</span>}
            </div>
            <p className="mt-5 text-ui text-slate-600 max-w-xl">Only you and the hiring team see this page. Anyone with the link can open it, so keep it to yourself.</p>
            {app?.withdrawn && <div className="mt-6"><Notice tone="info">You withdrew this application. If you change your mind, write to us below.</Notice></div>}

            <section className="mt-10 card p-5 sm:p-7" aria-label="Conversation">
              {thread.messages.length ? <Conversation messages={thread.messages} me="sender" /> : (
                <p className="text-body text-slate-600">
                  {app ? 'Have a question about your application, or need an adjustment for an interview? Write to the hiring team here. A person reads every message.' : 'No messages yet.'}
                </p>
              )}
              <div className="mt-7 pt-6 border-t hairline">
                <Composer onSend={send} placeholder="Write to the hiring team" />
              </div>
            </section>

            {app?.can_withdraw && (
              <section className="mt-10 flex flex-wrap items-center justify-between gap-4 border-t border-slate-900/10 pt-6">
                <div className="max-w-md">
                  <h2 className="text-title font-semibold text-slate-900">Withdraw your application</h2>
                  <p className="mt-1 text-ui text-slate-600">If you no longer want to be considered{thread.job_title ? ` for ${thread.job_title}` : ''}, you can withdraw. The hiring team is told straight away.</p>
                </div>
                <button type="button" className="btn btn-danger" onClick={() => setConfirming(true)}>Withdraw my application</button>
              </section>
            )}
          </>
        )}
      </div>
      <Modal open={confirming} title="Withdraw your application?" onClose={() => setConfirming(false)}
        footer={<>
          <button type="button" className="btn btn-secondary" onClick={() => setConfirming(false)}>Keep my application</button>
          <button type="button" className="btn btn-danger" disabled={withdrawing} onClick={withdraw}>{withdrawing ? 'Withdrawing' : 'Withdraw'}</button>
        </>}>
        <p className="text-body text-slate-700">We’ll stop considering you{thread?.job_title ? ` for ${thread.job_title}` : ''} and tell the hiring team straight away. If you change your mind later, write to us on this page.</p>
        {withdrawError && <div className="mt-4"><Notice tone="error">{withdrawError}</Notice></div>}
      </Modal>
    </Shell>
  );
}
