import React, { useEffect, useState } from 'react';
import { ArrowRight, Eye, EyeOff } from 'lucide-react';
import { useAuth, ROLE_HOME } from '../lib/auth';
import { navigate, Link } from '../lib/router';
import { Notice, Spinner } from '../components/ui';
import { BrandMark, Constellation, LiveClock, Ruler } from '../components/visuals';

const ROLES = [
  ['01', 'Recruiters', 'Post jobs, review applications, schedule AI interviews.'],
  ['02', 'Hiring managers', 'Raise hiring requests and decide on interviewed candidates.'],
  ['03', 'Admins', 'Manage people, roles and the health of the system.'],
];

export default function Login() {
  const { login } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [show, setShow] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { document.title = 'Sign in · TalentOps'; }, []);

  const submit = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      const user = await login(email, password);
      const next = new URLSearchParams(window.location.search).get('next');
      navigate(next && next.startsWith('/') ? next : ROLE_HOME[user.role], { replace: true });
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen grid lg:grid-cols-[1.15fr_1fr] bg-paper">
      {/* ink panel */}
      <section className="relative hidden lg:flex flex-col bg-ink text-cream overflow-hidden grain">
        <div className="absolute inset-0 bg-grid-ink" />
        <div className="absolute inset-x-0 top-6 bottom-[34%]"><Constellation points={1100} flags={['REQ-014 · OPEN', 'APP-208 · 0.91 MATCH', 'INTERVIEW · LIVE', 'DECISION · ADVANCE']} /></div>
        <div className="absolute inset-x-0 bottom-0 h-[52%] bg-gradient-to-t from-ink via-ink/85 to-transparent pointer-events-none" />
        <Ruler count={16} className="absolute left-5 top-28 bottom-28 text-cream/50" />
        <header className="relative z-10 flex items-center justify-between px-12 h-20 border-b border-white/[0.06]">
          <div className="flex items-center gap-3"><BrandMark size={30} /><span className="font-display text-[17px] font-medium">TalentOps</span></div>
          <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-cream/40">Fig. 00 / Staff access</span>
        </header>
        <div className="relative z-10 mt-auto px-12 pb-10 pointer-events-none">
          <p className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-signal-300 mb-5">(00) Hiring / Interview / Decide</p>
          <h1 className="display text-[54px] max-w-[560px]">Structured interviews.<br /><span className="text-cream/40">Human decisions.</span></h1>
        </div>
        <footer className="relative z-10 grid grid-cols-3 border-t border-white/[0.06]">
          {ROLES.map(([n, title, text]) => (
            <div key={n} className="px-6 py-5 border-r border-white/[0.06] last:border-r-0">
              <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-cream/40">{n} — {title}</p>
              <p className="mt-2 text-[12.5px] leading-relaxed text-cream/65">{text}</p>
            </div>
          ))}
        </footer>
      </section>

      {/* form */}
      <section className="relative flex flex-col">
        <div className="flex items-center justify-between px-6 sm:px-10 h-20">
          <div className="flex items-center gap-3 lg:invisible"><BrandMark size={28} tone="light" /><span className="font-display text-[16px] font-medium">TalentOps</span></div>
          <LiveClock className="text-[10.5px] text-slate-400 tracking-[0.06em]" />
        </div>
        <div className="flex-1 flex items-center justify-center px-6 sm:px-10 pb-16">
          <form onSubmit={submit} className="w-full max-w-[380px] stagger" noValidate>
            <p className="eyebrow flex items-center gap-2" style={{ '--i': 0 }}><span className="w-1.5 h-1.5 bg-brand-500" />Staff sign in</p>
            <h2 className="display text-[40px] mt-4 text-slate-950" style={{ '--i': 1 }}>Welcome back.</h2>
            <p className="mt-3 text-[14px] text-slate-500" style={{ '--i': 2 }}>Use your work account. You'll land on the workspace for your role.</p>

            <div className="mt-9 space-y-5" style={{ '--i': 3 }}>
              {error && <Notice tone="error">{error}</Notice>}
              <div>
                <label htmlFor="email" className="label">Work email</label>
                <input id="email" type="email" autoComplete="username" required value={email} onChange={e => setEmail(e.target.value)} className="input h-11" placeholder="name@company.com" />
              </div>
              <div>
                <label htmlFor="password" className="label">Password</label>
                <div className="relative">
                  <input id="password" type={show ? 'text' : 'password'} autoComplete="current-password" required value={password} onChange={e => setPassword(e.target.value)} className="input h-11 pr-11" />
                  <button type="button" onClick={() => setShow(s => !s)} className="absolute right-1.5 top-1.5 w-8 h-8 inline-flex items-center justify-center rounded-md text-slate-400 hover:text-slate-900" aria-label={show ? 'Hide password' : 'Show password'}>
                    {show ? <EyeOff size={16} /> : <Eye size={16} />}
                  </button>
                </div>
              </div>
              <button type="submit" disabled={busy} className="btn btn-primary btn-lg w-full justify-between group">
                <span>{busy ? 'Signing in' : 'Sign in'}</span>
                {busy ? <Spinner size={16} className="text-cream" /> : <ArrowRight size={16} className="transition-transform group-hover:translate-x-0.5" />}
              </button>
            </div>

            <div className="mt-10 pt-6 border-t border-dashed border-slate-900/15 space-y-2 text-[12.5px] text-slate-500" style={{ '--i': 4 }}>
              <p>Accounts are created by an admin. Ask your admin for access or a password reset.</p>
              <p>Looking for a job? <Link to="/careers" className="link text-slate-900">See open roles</Link>. Interview candidates join through the link in their email.</p>
            </div>
          </form>
        </div>
      </section>
    </div>
  );
}
