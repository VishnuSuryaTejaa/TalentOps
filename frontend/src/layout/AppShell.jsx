import React, { useEffect, useMemo, useState } from 'react';
import { LayoutDashboard, Users, CalendarClock, ClipboardCheck, Scale, ServerCog, UserCog, ScrollText, LogOut, Menu, X, Briefcase, Link2, ClipboardList, ExternalLink, Gauge, Code2 } from 'lucide-react';
import { Link, navigate } from '../lib/router';
import { useAuth } from '../lib/auth';
import { API_BASE } from '../lib/api';
import { Avatar, ShellContext } from '../components/ui';
import { BrandMark, LiveClock, idx } from '../components/visuals';

const RECRUITING = [
  { to: '/recruiter', label: 'Overview', icon: LayoutDashboard, exact: true },
  { to: '/recruiter/jobs', label: 'Jobs & applications', icon: Briefcase, also: ['/recruiter/applications'] },
  { to: '/recruiter/candidates', label: 'Candidates', icon: Users },
  { to: '/recruiter/interviews', label: 'Interviews', icon: CalendarClock },
  { to: '/recruiter/job-boards', label: 'Job boards', icon: Link2 },
  { to: '/recruiter/tasks', label: 'Coding tasks', icon: Code2 },
];
const HIRING = [
  { to: '/manager', label: 'Overview', icon: LayoutDashboard, exact: true },
  { to: '/manager/requests', label: 'Hiring requests', icon: ClipboardList, also: ['/manager/jobs'] },
  { to: '/manager/interviews', label: 'Interview reviews', icon: ClipboardCheck, also: ['/manager/review'] },
  { to: '/manager/fairness', label: 'Fairness', icon: Scale },
  { to: '/manager/tasks', label: 'Coding tasks', icon: Code2 },
];
const ADMIN = [
  { to: '/admin', label: 'System health', icon: ServerCog, exact: true },
  { to: '/admin/users', label: 'Users & roles', icon: UserCog },
  { to: '/admin/audit', label: 'Email & activity log', icon: ScrollText },
  { to: '/admin/evaluator', label: 'Evaluator health', icon: Gauge },
];

export const NAV = {
  recruiter: [{ section: 'Recruiting', items: RECRUITING }],
  hiring_manager: [{ section: 'Hiring', items: HIRING }],
  admin: [
    { section: 'Administration', items: ADMIN },
    { section: 'Recruiting', items: RECRUITING.map(i => ({ ...i, label: i.label === 'Overview' ? 'Recruiting overview' : i.label })) },
    { section: 'Hiring decisions', items: HIRING.map(i => ({ ...i, label: i.label === 'Overview' ? 'Hiring overview' : i.label })) },
  ],
};

const ROLE_TAGLINE = { recruiter: 'Recruiting', hiring_manager: 'Hiring manager', admin: 'Admin console' };

function isActive(item, path) {
  if (item.exact) return path === item.to;
  return path === item.to || path.startsWith(`${item.to}/`) || (item.also || []).some(p => path.startsWith(`${p}/`));
}

function NavList({ role, path, onNavigate }) {
  let n = 0;
  return (
    <nav className="flex-1 overflow-y-auto px-3 py-5 space-y-7" aria-label="Main">
      {NAV[role].map((group, gi) => (
        <div key={gi}>
          <p className="px-3 mb-2 font-mono text-[9.5px] uppercase tracking-[0.16em] text-cream/35">{group.section}</p>
          <ul className="space-y-px">
            {group.items.map(item => {
              n += 1;
              const active = isActive(item, path);
              const Icon = item.icon;
              return (
                <li key={item.to}>
                  <Link to={item.to} onClick={onNavigate} aria-current={active ? 'page' : undefined}
                    className={`group relative flex items-center gap-3 rounded-[9px] px-3 h-9 text-[13px] transition-colors ${active ? 'bg-white/[0.07] text-cream' : 'text-cream/55 hover:text-cream hover:bg-white/[0.035]'}`}>
                    <span className={`absolute left-0 top-2 bottom-2 w-[2px] rounded-full bg-brand-500 transition-opacity ${active ? 'opacity-100' : 'opacity-0'}`} />
                    <Icon size={15} strokeWidth={1.7} className={active ? 'text-brand-400' : 'text-cream/40 group-hover:text-cream/70'} />
                    <span className="flex-1 truncate">{item.label}</span>
                    <span className="font-mono text-[9.5px] text-cream/25">{idx(n)}</span>
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

function useSystemStatus() {
  const [ok, setOk] = useState(null);
  useEffect(() => {
    let alive = true;
    const ping = () => fetch(`${API_BASE}/api/health`).then(r => alive && setOk(r.ok)).catch(() => alive && setOk(false));
    ping();
    const t = setInterval(ping, 60000);
    return () => { alive = false; clearInterval(t); };
  }, []);
  return ok;
}

function Sidebar({ user, path, onNavigate, onLogout }) {
  return (
    <div className="relative flex h-full flex-col bg-ink text-cream grain">
      <div className="flex items-center gap-3 px-5 h-[68px] border-b border-white/[0.06]">
        <BrandMark size={28} />
        <div className="leading-tight">
          <p className="font-display text-[15px] font-medium tracking-[-0.01em]">TalentOps</p>
          <p className="font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/40">{ROLE_TAGLINE[user.role]}</p>
        </div>
      </div>
      <NavList role={user.role} path={path} onNavigate={onNavigate} />
      <div className="px-3 pb-2">
        <a href="/careers" target="_blank" rel="noreferrer" className="flex items-center justify-between rounded-[9px] px-3 h-9 text-[12.5px] text-cream/50 hover:text-cream hover:bg-white/[0.035] transition-colors">
          Public careers site <ExternalLink size={13} />
        </a>
      </div>
      <div className="border-t border-white/[0.06] p-3">
        <div className="flex items-center gap-3 rounded-[10px] px-2 py-2">
          <Avatar name={user.name} />
          <div className="min-w-0 flex-1">
            <p className="text-[13px] font-medium truncate">{user.name}</p>
            <p className="font-mono text-[10px] text-cream/40 truncate">{user.email}</p>
          </div>
          <button type="button" onClick={onLogout} className="w-8 h-8 inline-flex items-center justify-center rounded-lg text-cream/45 hover:text-cream hover:bg-white/[0.07] transition-colors" title="Sign out" aria-label="Sign out"><LogOut size={15} /></button>
        </div>
      </div>
    </div>
  );
}

export default function AppShell({ path, children }) {
  const { user, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const status = useSystemStatus();
  const handleLogout = () => { logout(); navigate('/login', { replace: true }); };

  // Work out "02 / Jobs & applications" for the page header + breadcrumb.
  const shell = useMemo(() => {
    let n = 0;
    for (const group of NAV[user.role]) {
      for (const item of group.items) {
        n += 1;
        if (isActive(item, path)) return { index: idx(n), section: group.section, page: item.label };
      }
    }
    return { index: null, section: null, page: null };
  }, [user.role, path]);

  useEffect(() => { document.title = shell.page ? `${shell.page} · TalentOps` : 'TalentOps'; }, [shell.page]);
  useEffect(() => { setOpen(false); }, [path]);

  return (
    <ShellContext.Provider value={shell}>
      <div className="min-h-screen lg:pl-[264px]">
        <aside className="hidden lg:block fixed inset-y-0 left-0 w-[264px] z-30">
          <Sidebar user={user} path={path} onLogout={handleLogout} />
        </aside>

        {/* top bar */}
        <div className="sticky top-0 z-20 h-14 flex items-center gap-3 px-4 sm:px-6 lg:px-10 bg-paper/80 backdrop-blur-md border-b hairline">
          <button type="button" className="lg:hidden btn btn-ghost btn-sm w-9 px-0" onClick={() => setOpen(true)} aria-label="Open menu"><Menu size={18} /></button>
          <nav aria-label="Breadcrumb" className="flex items-center gap-2 font-mono text-[10.5px] uppercase tracking-[0.12em] text-slate-400 min-w-0">
            <span className="hidden sm:inline">TalentOps</span>
            <span className="hidden sm:inline text-slate-300">/</span>
            <span className="hidden sm:inline truncate">{shell.section || ROLE_TAGLINE[user.role]}</span>
            {shell.page && <><span className="hidden sm:inline text-slate-300">/</span><span className="text-slate-900 truncate">{shell.page}</span></>}
          </nav>
          <div className="ml-auto flex items-center gap-5">
            <span className="hidden md:inline-flex items-center gap-2 font-mono text-[10px] uppercase tracking-[0.12em] text-slate-500" title="Backend health">
              <span className={`w-1.5 h-1.5 rounded-full ${status === false ? 'bg-rose-500' : status ? 'bg-emerald-500' : 'bg-slate-300'}`} />
              {status === false ? 'Service offline' : status ? 'All systems normal' : 'Checking'}
            </span>
            <LiveClock className="hidden sm:inline text-[10.5px] text-slate-500 tracking-[0.06em]" />
          </div>
        </div>

        {open && (
          <div className="lg:hidden fixed inset-0 z-40">
            <div className="absolute inset-0 bg-ink/50 backdrop-blur-[2px] animate-fade-in" onClick={() => setOpen(false)} />
            <aside className="absolute inset-y-0 left-0 w-[280px] max-w-[86%] animate-fade-up">
              <button type="button" className="absolute right-3 top-5 z-10 w-8 h-8 inline-flex items-center justify-center rounded-lg text-cream/60 hover:text-cream" onClick={() => setOpen(false)} aria-label="Close menu"><X size={18} /></button>
              <Sidebar user={user} path={path} onNavigate={() => setOpen(false)} onLogout={handleLogout} />
            </aside>
          </div>
        )}

        <main key={path} className="px-4 sm:px-6 lg:px-10 pt-8 pb-16 max-w-[1320px] mx-auto">{children}</main>
      </div>
    </ShellContext.Provider>
  );
}
