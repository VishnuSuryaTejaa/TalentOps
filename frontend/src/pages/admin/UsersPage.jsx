import React, { useCallback, useEffect, useState } from 'react';
import { UserPlus, KeyRound } from 'lucide-react';
import { api } from '../../lib/api';
import { useAuth } from '../../lib/auth';
import { PageHeader, Card, Loading, Notice, Modal, Spinner, Avatar } from '../../components/ui';

const ROLE_HELP = {
  recruiter: 'Adds candidates, schedules and manages interviews.',
  hiring_manager: 'Reviews interviews and records hiring decisions.',
  admin: 'Full access, including users and system settings.',
};

function UserModal({ mode, user, roles, onClose, onSaved }) {
  const [form, setForm] = useState({ email: '', name: '', role: 'recruiter', password: '' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { setForm({ email: '', name: '', role: 'recruiter', password: '' }); setError(''); }, [mode, user]);
  if (!mode) return null;
  const set = k => e => setForm(f => ({ ...f, [k]: e.target.value }));
  const submit = async (e) => {
    e.preventDefault(); setBusy(true); setError('');
    try {
      if (mode === 'create') await api('/api/admin/users', { method: 'POST', body: form });
      else await api(`/api/admin/users/${encodeURIComponent(user.email)}`, { method: 'PATCH', body: { password: form.password } });
      onSaved(mode === 'create' ? `Account created for ${form.email}. Share the password with them securely.` : `Password reset for ${user.email}.`);
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };
  return (
    <Modal open title={mode === 'create' ? 'Add a staff account' : `Reset password — ${user.name}`} onClose={onClose}
      footer={<>
        <button type="button" className="btn btn-secondary" onClick={onClose}>Cancel</button>
        <button type="submit" form="user-form" className="btn btn-primary" disabled={busy}>{busy && <Spinner size={16} className="text-white" />} {mode === 'create' ? 'Create account' : 'Reset password'}</button>
      </>}>
      <form id="user-form" onSubmit={submit} className="space-y-4">
        {error && <Notice tone="error">{error}</Notice>}
        {mode === 'create' && (
          <>
            <div><label htmlFor="u-name" className="label">Full name</label><input id="u-name" className="input" value={form.name} onChange={set('name')} required /></div>
            <div><label htmlFor="u-email" className="label">Work email</label><input id="u-email" type="email" className="input" value={form.email} onChange={set('email')} required /></div>
            <div>
              <label htmlFor="u-role" className="label">Role</label>
              <select id="u-role" className="input" value={form.role} onChange={set('role')}>
                {roles.map(r => <option key={r.id} value={r.id}>{r.label}</option>)}
              </select>
              <p className="text-caption text-slate-600 mt-1.5">{ROLE_HELP[form.role]}</p>
            </div>
          </>
        )}
        <div>
          <label htmlFor="u-pass" className="label">{mode === 'create' ? 'Temporary password' : 'New password'}</label>
          <input id="u-pass" type="password" autoComplete="new-password" minLength={10} className="input" value={form.password} onChange={set('password')} required />
          <p className="text-caption text-slate-600 mt-1.5">At least 10 characters.</p>
        </div>
      </form>
    </Modal>
  );
}

export default function UsersPage() {
  const { user: me } = useAuth();
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [modal, setModal] = useState({ mode: null, user: null });

  const load = useCallback(() => api('/api/admin/users').then(setData).catch(e => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  const update = async (u, patch) => {
    setError(''); setMessage('');
    try { await api(`/api/admin/users/${encodeURIComponent(u.email)}`, { method: 'PATCH', body: patch }); load(); }
    catch (e) { setError(e.message); }
  };

  return (
    <>
      <PageHeader title="Users & roles" description="Each role gets its own dashboard and permissions."
        actions={<button type="button" className="btn btn-primary" onClick={() => setModal({ mode: 'create', user: null })}><UserPlus size={16} /> Add account</button>} />
      <div className="space-y-4">
        {message && <Notice tone="success" onClose={() => setMessage('')}>{message}</Notice>}
        {error && <Notice tone="error" onClose={() => setError('')}>{error}</Notice>}
        <div className="grid sm:grid-cols-3 gap-4">
          {Object.entries(ROLE_HELP).map(([id, text]) => (
            <div key={id} className="card p-4">
              <p className="text-body font-semibold text-slate-900">{data?.roles.find(r => r.id === id)?.label || id}</p>
              <p className="text-caption text-slate-600 mt-1">{text}</p>
              <p className="text-caption text-slate-500 mt-2">{data ? data.users.filter(u => u.role === id && u.active).length : '—'} active</p>
            </div>
          ))}
        </div>
        <Card bodyClassName="p-0">
          {!data ? <Loading /> : (
            <ul className="divide-y divide-slate-100">
              {data.users.map(u => {
                const self = u.email === me.email;
                return (
                  <li key={u.email} className="flex flex-col sm:flex-row sm:items-center gap-3 px-5 py-3.5">
                    <div className="flex items-center gap-3 min-w-0 flex-1">
                      <Avatar name={u.name} />
                      <div className="min-w-0">
                        <p className={`text-body font-medium truncate ${u.active ? 'text-slate-900' : 'text-slate-600'}`}>{u.name}{self && <span className="ml-2 text-caption font-normal text-slate-500">(you)</span>}{!u.active && <span className="ml-2 badge bg-slate-100 text-slate-600">Deactivated</span>}</p>
                        <p className="text-caption text-slate-600 truncate">{u.email}</p>
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <select aria-label={`Role for ${u.name}`} className="input py-1.5 w-40" value={u.role} disabled={self} onChange={e => update(u, { role: e.target.value })}>
                        {data.roles.map(r => <option key={r.id} value={r.id}>{r.label}</option>)}
                      </select>
                      <button type="button" className="btn btn-secondary btn-sm" onClick={() => setModal({ mode: 'reset', user: u })}><KeyRound size={14} /> Reset</button>
                      <button type="button" className={`btn btn-sm ${u.active ? 'btn-danger' : 'btn-secondary'}`} disabled={self}
                        onClick={() => update(u, { active: !u.active })}>{u.active ? 'Deactivate' : 'Reactivate'}</button>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>
      </div>
      <UserModal mode={modal.mode} user={modal.user} roles={data?.roles || []} onClose={() => setModal({ mode: null, user: null })}
        onSaved={(msg) => { setModal({ mode: null, user: null }); setMessage(msg); load(); }} />
    </>
  );
}
