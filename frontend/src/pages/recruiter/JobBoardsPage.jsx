import React, { useCallback, useEffect, useState } from 'react';
import { Link2, CheckCircle2, Plug, Unplug, FlaskConical } from 'lucide-react';
import { api } from '../../lib/api';
import { PageHeader, Card, Loading, Notice, Modal, formatDateTime } from '../../components/ui';
import { CopyLinkButton } from '../../components/interviews';

const LOGO = {
  linkedin: ['in', 'bg-[#0a66c2] text-white'],
  naukri: ['N', 'bg-[#275df5] text-white'],
  indeed: ['i', 'bg-[#003a9b] text-white'],
  webhook: ['{ }', 'bg-slate-800 text-white text-caption'],
};

function ConnectModal({ board, onClose, onSaved }) {
  const [values, setValues] = useState({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!board) return;
    // Secrets come back masked; leave those blank so the stored value is kept unless replaced.
    setValues(Object.fromEntries(board.fields.map(f => [f.key, f.secret ? '' : (board.config?.[f.key] || '')])));
    setError('');
  }, [board]);
  if (!board) return null;
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setError('');
    try { await api(`/api/integrations/${board.id}`, { method: 'PUT', body: values }); onSaved(); onClose(); }
    catch (err) { setError(err.message); } finally { setBusy(false); }
  };
  return (
    <Modal open={!!board} onClose={onClose} title={`${board.connected ? 'Update' : 'Connect'} ${board.name}`} wide
      footer={<><button type="button" className="btn btn-secondary" onClick={onClose}>Cancel</button><button type="submit" form="conn-form" className="btn btn-primary" disabled={busy}>{busy ? 'Saving…' : board.connected ? 'Save' : 'Connect'}</button></>}>
      <form id="conn-form" onSubmit={submit} className="space-y-4">
        <p className="text-body text-slate-600">{board.description}</p>
        {board.id === 'linkedin' && <Notice tone="info">Create an app at developer.linkedin.com with the "Share on LinkedIn" product (or Community Management API for company pages), then paste an OAuth access token here. Tokens usually last 60 days.</Notice>}
        {['naukri', 'indeed'].includes(board.id) && <Notice tone="info">{board.name} doesn't offer a public self-serve posting API. Use the endpoint from your {board.name} partner/ATS integration, or a Zapier, Make or n8n workflow that creates the {board.name} listing from our event.</Notice>}
        {board.fields.map(f => (
          <div key={f.key}>
            <label className="label" htmlFor={`f-${f.key}`}>{f.label}{f.optional && <span className="font-normal text-slate-500"> (optional)</span>}</label>
            <input id={`f-${f.key}`} className="input font-mono text-caption" type={f.secret ? 'password' : 'text'} autoComplete="off"
              placeholder={f.secret && board.config?.[f.key] ? `Saved (${board.config[f.key]}). Leave blank to keep.` : (f.placeholder || '')}
              value={values[f.key] || ''} onChange={e => setValues(v => ({ ...v, [f.key]: e.target.value }))} />
            {f.help && <p className="text-caption text-slate-600 mt-1">{f.help}</p>}
          </div>
        ))}
        {error && <Notice tone="error">{error}</Notice>}
      </form>
    </Modal>
  );
}

export default function JobBoardsPage() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState(null);
  const [editing, setEditing] = useState(null);
  const [busy, setBusy] = useState('');

  const load = useCallback(() => api('/api/integrations').then(setData).catch(e => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  const act = async (board, fn, ok) => {
    setBusy(board.id); setError(''); setNotice(null);
    try { const r = await fn(); if (ok) setNotice({ tone: 'success', text: typeof ok === 'function' ? ok(r) : ok }); await load(); }
    catch (e) { setError(e.message); } finally { setBusy(''); }
  };

  return (
    <>
      <PageHeader title="Job boards" description="Connect your hiring accounts. When you publish a job, it's posted to every connected board with a link back to its page on your careers site, where candidates apply." />
      {error && <div className="mb-4"><Notice tone="error" onClose={() => setError('')}>{error}</Notice></div>}
      {notice && <div className="mb-4"><Notice tone={notice.tone} onClose={() => setNotice(null)}>{notice.text}</Notice></div>}
      {!data ? <Loading /> : (
        <>
          <Card className="mb-5" bodyClassName="p-4 flex flex-col sm:flex-row sm:items-center gap-3">
            <Link2 size={18} className="text-brand-600 shrink-0" />
            <div className="flex-1 min-w-0"><p className="text-body font-medium text-slate-900">Your careers site</p><p className="text-caption text-slate-600 truncate">{data.careers_url}</p></div>
            <CopyLinkButton url={data.careers_url} label="Copy link" />
          </Card>
          <div className="grid md:grid-cols-2 gap-4">
            {data.integrations.map(b => {
              const [mark, cls] = LOGO[b.id] || ['?', 'bg-slate-200'];
              return (
                <Card key={b.id} bodyClassName="p-5 flex flex-col h-full">
                  <div className="flex items-start gap-3">
                    <span className={`w-10 h-10 rounded-lg flex items-center justify-center font-bold ${cls}`}>{mark}</span>
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2"><h2 className="font-semibold text-slate-900">{b.name}</h2>{b.connected && <span className="badge bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20"><CheckCircle2 size={12} /> Connected</span>}</div>
                      <p className="text-body text-slate-600 mt-0.5">{b.description}</p>
                    </div>
                  </div>
                  {b.connected && (
                    <div className="mt-4 text-caption text-slate-600 space-y-1">
                      <p>Connected by {b.connected_by} · {formatDateTime(b.connected_at)}</p>
                      <label className="flex items-center gap-2 text-body text-slate-700 pt-1">
                        <input type="checkbox" className="h-4 w-4 rounded border-slate-300 text-brand-600" checked={b.auto_post} disabled={busy === b.id}
                          onChange={e => act(b, () => api(`/api/integrations/${b.id}`, { method: 'PATCH', body: { auto_post: e.target.checked } }))} />
                        Post new jobs here automatically
                      </label>
                    </div>
                  )}
                  <div className="mt-auto pt-4 flex flex-wrap gap-2">
                    {b.connected ? <>
                      <button type="button" className="btn btn-secondary btn-sm" onClick={() => setEditing(b)}>Settings</button>
                      <button type="button" className="btn btn-secondary btn-sm" disabled={busy === b.id} onClick={() => act(b, () => api(`/api/integrations/${b.id}/test`, { method: 'POST' }), r => r.message)}><FlaskConical size={14} /> Test</button>
                      <button type="button" className="btn btn-ghost btn-sm text-rose-600" disabled={busy === b.id} onClick={() => window.confirm(`Disconnect ${b.name}?`) && act(b, () => api(`/api/integrations/${b.id}`, { method: 'DELETE' }), `${b.name} disconnected.`)}><Unplug size={14} /> Disconnect</button>
                    </> : <button type="button" className="btn btn-primary btn-sm" onClick={() => setEditing(b)}><Plug size={14} /> Connect</button>}
                  </div>
                </Card>
              );
            })}
          </div>
        </>
      )}
      <ConnectModal board={editing} onClose={() => setEditing(null)} onSaved={() => { setNotice({ tone: 'success', text: 'Connection saved.' }); load(); }} />
    </>
  );
}
