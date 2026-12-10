import React, { useEffect, useMemo, useState } from 'react';
import { LayoutDashboard, Users, CalendarClock, ClipboardCheck, Scale, ServerCog, UserCog, ScrollText, LogOut, Menu, X, Briefcase, Link2, ClipboardList, ExternalLink, Gauge, Code2, MessagesSquare, MessageSquareHeart } from 'lucide-react';
import { Link, navigate } from '../lib/router';
import { useAuth } from '../lib/auth';
import { API_BASE, api } from '../lib/api';
import { Avatar } from '../components/ui';
import { BrandMark, LiveClock } from '../components/visuals';
import FeedbackButton from '../components/FeedbackButton';
import { MESSAGES_CHANGED } from '../lib/messages';

const RECRUITING = [
  { to: '/recruiter', label: 'Overview', icon: LayoutDashboard, exact: true },
  { to: '/recruiter/jobs', label: 'Jobs & applications', icon: Briefcase, also: ['/recruiter/applications'] },
  { to: '/recruiter/candidates', label: 'Candidates', icon: Users },
  { to: '/recruiter/interviews', label: 'Interviews', icon: CalendarClock },
  { to: '/recruiter/messages', label: 'Messages', icon: MessagesSquare, count: 'candidate_open', countLabel: 'need a reply' },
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
  { to: '/admin/feedback', label: 'Feedback', icon: MessageSquareHeart, count: 'feedback_open', countLabel: 'need a reply' },
];
// Pages outside the navigation that still need a breadcrumb and a tab title.
const OTHER_PAGES = [{ to: '/feedback', label: 'Your feedback' }];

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

function NavList({ role, path, counts, onNavigate }) {
  return (
    <nav className="flex-1 overflow-y-auto px-3 py-5 space-y-7" aria-label="Main">
      {NAV[role].map((group, gi) => (
        <div key={gi}>
          <p className="eyebrow px-3 mb-2 text-cream/60">{group.section}</p>
          <ul className="space-y-px">
            {group.items.map(item => {
              const active = isActive(item, path);
              const Icon = item.icon;
              return (
                <li key={item.to}>
                  <Link to={item.to} onClick={onNavigate} aria-current={active ? 'page' : undefined}
                    className={`group relative flex items-center gap-3 rounded-[9px] px-3 h-9 text-ui transition-colors ${active ? 'bg-white/[0.07] text-cream' : 'text-cream/80 hover:text-cream hover:bg-white/[0.035]'}`}>
                    <span className={`absolute left-0 top-2 bottom-2 w-[2px] rounded-full bg-brand-500 transition-opacity ${active ? 'opacity-100' : 'opacity-0'}`} />
                    <Icon size={15} strokeWidth={1.7} className={active ? 'text-brand-400' : 'text-cream/60 group-hover:text-cream'} />
                    <span className="flex-1 truncate">{item.label}</span>
                    {item.count && counts?.[item.count] > 0 && (
                      <span className="count bg-white/10 text-cream" title={`${counts[item.count]} ${item.countLabel}`}>
                        {counts[item.count]}<span className="sr-only"> {item.countLabel}</span>
                      </span>
                    )}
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

/* The numbers on Messages, Feedback and the Feedback button (GET /api/messages/summary): checked every minute
   while the page is visible, on every new page, and straight after a reply or a status change. */
function useMessageSummary(path) {
  const [summary, setSummary] = useState({});
  useEffect(() => {
    let alive = true;
    const get = () => api('/api/messages/summary').then(d => alive && setSummary(d)).catch(() => {});
    get();
    const t = setInterval(() => { if (document.visibilityState === 'visible') get(); }, 60000);
    window.addEventListener(MESSAGES_CHANGED, get);
    return () => { alive = false; clearInterval(t); window.removeEventListener(MESSAGES_CHANGED, get); };
  }, [path]);
  return summary;
}

function Sidebar({ user, path, counts, onNavigate, onLogout }) {
  return (
    <div className="relative flex h-full flex-col bg-ink text-cream grain">
      <div className="flex items-center gap-3 px-5 h-[68px] border-b border-white/[0.06]">
        <BrandMark size={28} />
        <div className="leading-tight">
          <p className="font-display text-title font-medium tracking-[-0.01em]">TalentOps</p>
          <p className="eyebrow text-cream/60">{ROLE_TAGLINE[user.role]}</p>
        </div>
      </div>
      <NavList role={user.role} path={path} counts={counts} onNavigate={onNavigate} />
      <div className="px-3 pb-2">
        <a href="/careers" target="_blank" rel="noreferrer" className="flex items-center justify-between rounded-[9px] px-3 h-9 text-ui text-cream/60 hover:text-cream hover:bg-white/[0.035] transition-colors">
          Public careers site <ExternalLink size={13} />
        </a>
      </div>
      <div className="border-t border-white/[0.06] p-3">
        <div className="flex items-center gap-3 rounded-[10px] px-2 py-2">
          <Avatar name={user.name} />
          <div className="min-w-0 flex-1">
            <p className="text-ui font-medium truncate">{user.name}</p>
            <p className="text-caption text-cream/60 truncate">{user.email}</p>
          </div>
          <button type="button" onClick={onLogout} className="w-8 h-8 inline-flex items-center justify-center rounded-lg text-cream/60 hover:text-cream hover:bg-white/[0.07] transition-colors" title="Sign out" aria-label="Sign out"><LogOut size={15} /></button>
        </div>
      </div>
    </div>
  );
}

export default function AppShell({ path, children }) {
  const { user, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const status = useSystemStatus();
  const summary = useMessageSummary(path);
  const handleLogout = () => { logout(); navigate('/login', { replace: true }); };

  // The section and page for the breadcrumb and the browser tab's title.
  const shell = useMemo(() => {
    for (const group of NAV[user.role]) {
      for (const item of group.items) {
        if (isActive(item, path)) return { section: group.section, page: item.label };
      }
    }
    const other = OTHER_PAGES.find(item => isActive(item, path));
    return { section: null, page: other?.label || null };
  }, [user.role, path]);

  useEffect(() => { document.title = shell.page ? `${shell.page} · TalentOps` : 'TalentOps'; }, [shell.page]);
  useEffect(() => { setOpen(false); }, [path]);

  return (
    <>
      <div className="min-h-screen lg:pl-[264px]">
        <aside className="hidden lg:block fixed inset-y-0 left-0 w-[264px] z-30">
          <Sidebar user={user} path={path} counts={summary} onLogout={handleLogout} />
        </aside>

        {/* top bar */}
        <div className="sticky top-0 z-20 h-14 flex items-center gap-3 px-4 sm:px-6 lg:px-10 bg-paper/80 backdrop-blur-md border-b hairline">
          <button type="button" className="lg:hidden btn btn-ghost btn-sm w-9 px-0" onClick={() => setOpen(true)} aria-label="Open menu"><Menu size={18} /></button>
          <nav aria-label="Breadcrumb" className="flex items-center gap-2 text-ui text-slate-600 min-w-0">
            <span className="hidden sm:inline">TalentOps</span>
            <span className="hidden sm:inline text-slate-300" aria-hidden="true">/</span>
            <span className="hidden sm:inline truncate">{shell.section || ROLE_TAGLINE[user.role]}</span>
            {shell.page && <><span className="hidden sm:inline text-slate-300" aria-hidden="true">/</span><span className="font-medium text-slate-900 truncate">{shell.page}</span></>}
          </nav>
          <div className="ml-auto flex items-center gap-5">
            <span className="hidden md:inline-flex items-center gap-2 whitespace-nowrap text-caption text-slate-600" title="Backend health">
              <span className={`w-1.5 h-1.5 rounded-full ${status === false ? 'bg-rose-500' : status ? 'bg-emerald-500' : 'bg-slate-300'}`} />
              {status === false ? 'Service offline' : status ? 'All systems normal' : 'Checking'}
            </span>
            {/* the clock gives way to the Feedback button where the sidebar leaves the bar narrow */}
            <LiveClock className="hidden sm:inline lg:hidden xl:inline whitespace-nowrap text-caption text-slate-600" />
            <FeedbackButton unread={summary.mine_unread || 0} />
          </div>
        </div>

        {open && (
          <div className="lg:hidden fixed inset-0 z-40">
            <div className="absolute inset-0 bg-ink/50 backdrop-blur-[2px] animate-fade-in" onClick={() => setOpen(false)} />
            <aside className="absolute inset-y-0 left-0 w-[280px] max-w-[86%] animate-fade-up">
              <button type="button" className="absolute right-3 top-5 z-10 w-8 h-8 inline-flex items-center justify-center rounded-lg text-cream/60 hover:text-cream" onClick={() => setOpen(false)} aria-label="Close menu"><X size={18} /></button>
              <Sidebar user={user} path={path} counts={summary} onNavigate={() => setOpen(false)} onLogout={handleLogout} />
            </aside>
          </div>
        )}

        <main key={path} className="px-4 sm:px-6 lg:px-10 pt-8 pb-16 max-w-[1320px] mx-auto">{children}</main>
      </div>
    </>
  );
}
