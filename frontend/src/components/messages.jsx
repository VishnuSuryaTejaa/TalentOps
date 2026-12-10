import React, { useState } from 'react';
import { AlertTriangle, Copy, Check, Lock, Send } from 'lucide-react';
import { Pill, formatDateTime, relativeTime } from './ui';
import { ROLE_LABEL } from '../lib/messages';

/* Pieces shared by the candidate's private message page, the staff inboxes and "Your feedback"
   (app/services/threads.py). Light surfaces only; the interview room has its own (RoomHelp.jsx). */


const STATUS = {
  team: { open: ['Needs reply', 'amber'], waiting: ['Waiting on them', 'sky'], closed: ['Resolved', 'slate'] },
  sender: { open: ['Waiting for a reply', 'amber'], waiting: ['Answered', 'emerald'], closed: ['Resolved', 'slate'] },
};
export function ThreadStatus({ status, side = 'team' }) {
  const [label, tone] = STATUS[side][status] || [status, 'slate'];
  return <Pill tone={tone}>{label}</Pill>;
}

const EMAIL = { sent: 'Also emailed to them', not_configured: 'Not emailed: email isn’t set up', delivery_error: 'Email failed to send', no_address: 'No email address to send to' };

function When({ at }) {
  return <time dateTime={at} title={formatDateTime(at)}>{relativeTime(at)}</time>;
}

/** A conversation. `me` is the side reading it: "sender" (their own messages on the right) or "team". */
export function Conversation({ messages, me, senderName = '' }) {
  return (
    <ol className="space-y-5" aria-label="Messages">
      {messages.map(m => {
        if (m.by === 'system' || (m.internal && m.by !== 'team')) {
          return (
            <li key={m.id} className="flex items-center justify-center gap-1.5 text-caption text-slate-600">
              {m.internal && <Lock size={11} className="text-slate-400" aria-label="Only the team sees this" />}
              <span>{m.text}</span><span aria-hidden="true">·</span><When at={m.at} />
            </li>
          );
        }
        if (m.internal) {
          return (
            <li key={m.id} className="rounded-[12px] border border-amber-700/15 bg-amber-50/80 px-4 py-3">
              <p className="flex flex-wrap items-center gap-x-2 text-caption text-amber-900">
                <Lock size={12} className="text-amber-600" /><span className="font-medium">Internal note</span>
                <span>{m.name}{m.role ? `, ${ROLE_LABEL[m.role] || m.role}` : ''}</span><span aria-hidden="true">·</span><When at={m.at} />
              </p>
              <p className="mt-1.5 text-body text-amber-900 whitespace-pre-wrap break-words">{m.text}</p>
            </li>
          );
        }
        const mine = m.by === me;
        const who = mine && me === 'sender' ? 'You'
          : m.by === 'team' ? [m.name, m.team || ROLE_LABEL[m.role]].filter(Boolean).join(' · ')
          : m.name || senderName;
        return (
          <li key={m.id} className={`flex flex-col ${mine ? 'items-end' : 'items-start'}`}>
            <p className="mb-1.5 flex flex-wrap items-center gap-x-2 text-caption text-slate-600">
              <span className="font-medium text-slate-800">{who}</span><span aria-hidden="true">·</span><When at={m.at} />
            </p>
            <div className={`max-w-[88%] sm:max-w-[78%] rounded-[14px] px-4 py-3 ${mine ? 'bg-ink text-cream' : 'bg-white border border-slate-900/10 text-slate-800'}`}>
              {m.label && (
                <p className={`flex items-center gap-1.5 text-ui font-medium ${m.text ? 'mb-1' : ''} ${mine ? 'text-cream' : 'text-slate-900'}`}>
                  {m.report && <AlertTriangle size={13} className={mine ? 'text-brand-400' : 'text-rose-600'} />}{m.label}
                </p>
              )}
              {m.text && <p className="text-body whitespace-pre-wrap break-words">{m.text}</p>}
              {m.report && me === 'team' && m.report.turn && (
                <p className="mt-1.5 text-caption text-slate-600">
                  Sent during question {m.report.turn}{m.report.stage_label ? ` · ${m.report.stage_label}` : ''}{m.report.phase === 'lobby' ? ' · from the lobby' : ''}
                </p>
              )}
            </div>
            {me === 'team' && m.by === 'team' && m.email?.status && <p className="mt-1 text-caption text-slate-500">{EMAIL[m.email.status] || m.email.status}</p>}
            {me === 'team' && m.context && <ContextDetails context={m.context} className="mt-1.5 max-w-[78%]" />}
          </li>
        );
      })}
    </ol>
  );
}

/** The technical details attached to a report, folded. */
export function ContextDetails({ context, className = '' }) {
  if (!context || !Object.keys(context).length) return null;
  const rows = [['Page', context.page], ['Browser', context.browser], ['Screen size', context.viewport],
    ['Answering by', { voice: 'Speaking', typed: 'Typing' }[context.answer_mode] || context.answer_mode],
    ['Connection', context.online === false ? 'Offline' : context.online ? 'Online' : null],
    ['App version', context.app_version], ['Server version', context.server_version], ['Browser details', context.user_agent]].filter(([, v]) => v);
  return (
    <details className={`group text-caption text-slate-600 ${className}`}>
      <summary className="cursor-pointer select-none font-medium text-slate-700 hover:text-slate-900">Technical details</summary>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
        {rows.map(([k, v]) => <React.Fragment key={k}><dt>{k}</dt><dd className="text-slate-800 break-all">{String(v)}</dd></React.Fragment>)}
      </dl>
      {context.errors?.length > 0 && (
        <ul className="mt-2 space-y-1">
          {context.errors.map((e, i) => <li key={i} className="font-mono text-micro text-rose-800 break-all">{e.message}{e.where ? ` (${e.where})` : ''}</li>)}
        </ul>
      )}
    </details>
  );
}

/** Write a message. With `allowInternal`, staff choose between a reply and a note only the team sees. */
export function Composer({ onSend, allowInternal = false, replyLabel = 'Reply', placeholder = 'Write a message', disabledReply = '' }) {
  const [text, setText] = useState('');
  const [internal, setInternal] = useState(Boolean(disabledReply));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const send = async (e) => {
    e?.preventDefault();
    if (!text.trim() || busy) return;
    setBusy(true); setError('');
    try { await onSend({ text: text.trim(), internal }); setText(''); } catch (err) { setError(err.message); } finally { setBusy(false); }
  };
  return (
    <form onSubmit={send} className="space-y-2.5">
      {allowInternal && (
        <div className="inline-flex rounded-[10px] border border-slate-900/10 bg-white p-0.5" role="group" aria-label="Kind of message">
          {[[false, replyLabel], [true, 'Internal note']].map(([value, label]) => (
            <button key={label} type="button" aria-pressed={internal === value} disabled={!value && Boolean(disabledReply)}
              onClick={() => setInternal(value)}
              className={`h-8 px-3 rounded-[8px] text-caption font-medium transition-colors disabled:cursor-not-allowed ${internal === value ? (value ? 'bg-amber-100 text-amber-900' : 'bg-ink text-cream') : 'text-slate-600 hover:text-slate-900 disabled:hover:text-slate-600'}`}>
              {label}
            </button>
          ))}
        </div>
      )}
      <label className="sr-only" htmlFor="composer-text">{internal ? 'Internal note' : placeholder}</label>
      <textarea id="composer-text" rows={4} value={text} onChange={e => setText(e.target.value)} maxLength={4000}
        onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) send(e); }}
        placeholder={internal ? 'Only the team sees this note.' : placeholder}
        className={`input ${internal ? 'bg-amber-50/60 border-amber-700/20' : ''}`} />
      {error && <p className="text-ui text-rose-700" role="alert">{error}</p>}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="text-caption text-slate-500">{disabledReply || (internal ? 'Only the team sees internal notes.' : 'Ctrl or ⌘ + Enter sends.')}</span>
        <button type="submit" disabled={busy || !text.trim()} className={`btn btn-sm ${internal ? 'btn-secondary' : 'btn-primary'} disabled:opacity-50`}>
          <Send size={13} /> {busy ? 'Sending' : internal ? 'Add note' : 'Send'}
        </button>
      </div>
    </form>
  );
}

/** A private link to copy, with the full address. */
export function CopyLink({ path, label = 'Copy link' }) {
  const [copied, setCopied] = useState(false);
  const url = `${window.location.origin}${path}`;
  const copy = async () => {
    try { await navigator.clipboard.writeText(url); setCopied(true); setTimeout(() => setCopied(false), 2000); } catch { setCopied(false); }
  };
  return (
    <div className="flex items-stretch gap-2">
      <input readOnly value={url} aria-label="Private link" onFocus={e => e.target.select()} className="input h-9 min-w-0 flex-1 font-mono text-caption" />
      <button type="button" onClick={copy} className="btn btn-secondary btn-sm shrink-0">{copied ? <><Check size={13} /> Copied</> : <><Copy size={13} /> {label}</>}</button>
    </div>
  );
}
