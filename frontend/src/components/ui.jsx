import React, { createContext, useContext, useEffect, useRef } from 'react';
import { Loader2, AlertCircle, CheckCircle2, Info, X, ArrowUpRight } from 'lucide-react';

/* ── formatting ─────────────────────────────────────────────────────────── */
export function formatDateTime(iso, opts = {}) {
  if (!iso) return 'No time set';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 'No time set';
  return d.toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', ...opts });
}
export function formatTime(iso) {
  if (!iso) return '';
  return new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
}
export function relativeTime(iso) {
  if (!iso) return '';
  const diff = (new Date(iso).getTime() - Date.now()) / 1000;
  const abs = Math.abs(diff);
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
  if (abs < 60) return rtf.format(Math.round(diff), 'second');
  if (abs < 3600) return rtf.format(Math.round(diff / 60), 'minute');
  if (abs < 86400) return rtf.format(Math.round(diff / 3600), 'hour');
  return rtf.format(Math.round(diff / 86400), 'day');
}
export function initials(name = '') {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map(p => p[0]?.toUpperCase()).join('') || '?';
}

/* ── shell context: the current section's index/label, set by AppShell ──── */
export const ShellContext = createContext({ index: null, section: null, page: null });

/* ── layout ─────────────────────────────────────────────────────────────── */
export function PageHeader({ title, description, actions, eyebrow }) {
  const shell = useContext(ShellContext);
  const tag = eyebrow ?? (shell.index ? `${shell.index} / ${shell.page || ''}` : null);
  return (
    <header className="mb-8 animate-fade-up">
      <div className="flex flex-col gap-5 md:flex-row md:items-end md:justify-between">
        <div className="min-w-0">
          {tag && <p className="eyebrow mb-3 flex items-center gap-2"><span className="inline-block w-1.5 h-1.5 bg-brand-500" />{tag}</p>}
          <h1 className="display text-[30px] sm:text-[38px] text-slate-950">{title}</h1>
          {description && <p className="mt-2.5 text-[14.5px] text-slate-500 max-w-2xl">{description}</p>}
        </div>
        {actions && <div className="flex flex-wrap gap-2 md:justify-end">{actions}</div>}
      </div>
    </header>
  );
}

export function Card({ id, title, description, actions, children, className = '', bodyClassName = 'p-5', index }) {
  return (
    <section id={id} className={`card ${id ? 'scroll-mt-6' : ''} ${className}`}>
      {(title || actions) && (
        <header className="flex items-start justify-between gap-4 px-5 pt-4 pb-3.5 border-b hairline">
          <div className="min-w-0">
            {title && (
              <h2 className="flex items-center gap-2 text-[13.5px] font-semibold text-slate-900 tracking-[-0.005em]">
                {index && <span className="font-mono text-[10px] font-medium text-slate-400 tracking-[0.08em]">{index}</span>}
                {title}
              </h2>
            )}
            {description && <p className="text-[12.5px] text-slate-500 mt-0.5">{description}</p>}
          </div>
          {actions && <div className="flex gap-1.5 shrink-0 items-center">{actions}</div>}
        </header>
      )}
      <div className={bodyClassName}>{children}</div>
    </section>
  );
}

const TONES = {
  brand: 'text-brand-600',
  emerald: 'text-emerald-600',
  amber: 'text-amber-600',
  rose: 'text-rose-600',
  sky: 'text-signal-500',
  slate: 'text-slate-500',
};

/** Spec-sheet stat tile: mono label, large display numeral, index, optional hint. */
export function StatCard({ label, value, icon: Icon, tone = 'brand', hint, onClick, index }) {
  const Comp = onClick ? 'button' : 'div';
  return (
    <Comp onClick={onClick}
      className={`card group p-5 text-left flex flex-col justify-between min-h-[132px] ${onClick ? 'hover:border-slate-900/20 transition-colors cursor-pointer' : ''}`}>
      <span className="flex items-start justify-between gap-3">
        <span className="eyebrow leading-snug">{label}</span>
        {Icon ? <Icon size={15} strokeWidth={1.75} className={`${TONES[tone]} shrink-0`} /> : index && <span className="font-mono text-[10px] text-slate-400">{index}</span>}
      </span>
      <span className="mt-4 flex items-end justify-between gap-2">
        <span className="display text-[40px] leading-none text-slate-950 tabular-nums">{value ?? '—'}</span>
        {onClick && <ArrowUpRight size={16} className="text-slate-300 group-hover:text-slate-900 transition-colors mb-1" />}
      </span>
      {hint && <span className="block text-[12px] text-slate-500 mt-2">{hint}</span>}
    </Comp>
  );
}

/* ── status ─────────────────────────────────────────────────────────────── */
const DOT = {
  sky: 'bg-signal-500', amber: 'bg-amber-500', emerald: 'bg-emerald-500', slate: 'bg-slate-400',
  rose: 'bg-rose-500', orange: 'bg-brand-500', brand: 'bg-brand-500', violet: 'bg-violet-500',
};
const PILL = {
  sky: 'bg-signal-100/60 text-[#3346a8]', amber: 'bg-amber-50 text-amber-800', emerald: 'bg-emerald-50 text-emerald-800',
  slate: 'bg-slate-100 text-slate-700', rose: 'bg-rose-50 text-rose-800', orange: 'bg-brand-50 text-brand-700',
  brand: 'bg-brand-50 text-brand-700', violet: 'bg-violet-50 text-violet-800',
};
export function Pill({ tone = 'slate', children, pulse = false, className = '' }) {
  return (
    <span className={`badge ${PILL[tone] || PILL.slate} ${className}`}>
      <span className="relative inline-flex w-1.5 h-1.5">
        {pulse && <span className={`absolute inset-0 rounded-full ${DOT[tone]} animate-pulse-ring`} />}
        <span className={`relative w-1.5 h-1.5 rounded-full ${DOT[tone] || DOT.slate}`} />
      </span>
      {children}
    </span>
  );
}

const STATUS = {
  SCHEDULED: ['Scheduled', 'sky'],
  WAITING: ['In lobby', 'amber'],
  ACTIVE: ['Live', 'emerald'],
  COMPLETED: ['Completed', 'slate'],
  CANCELLED: ['Cancelled', 'rose'],
  MISSED: ['No-show', 'orange'],
  INTERRUPTED: ['Interrupted', 'amber'],
};
export function StatusBadge({ status }) {
  const [label, tone] = STATUS[status] || [status, 'slate'];
  return <Pill tone={tone} pulse={status === 'ACTIVE' || status === 'WAITING'}>{label}</Pill>;
}

const DECISION = { hire: ['Hire', 'emerald'], advance: ['Advance', 'brand'], hold: ['On hold', 'amber'], reject: ['Reject', 'rose'] };
export function DecisionBadge({ decision }) {
  if (!decision) return <span className="badge border border-dashed border-slate-900/20 text-slate-500">Awaiting decision</span>;
  const [label, tone] = DECISION[decision] || [decision, 'slate'];
  return <Pill tone={tone}>{label}</Pill>;
}

export function RecommendationBadge({ value }) {
  if (!value) return null;
  const v = String(value).toLowerCase();
  const tone = v.includes('strong') || v === 'hire' ? 'emerald' : v.includes('reject') || v.includes('no') ? 'rose' : 'amber';
  return (
    <span className={`badge ${PILL[tone]}`}>
      <span className="font-mono text-[9.5px] tracking-[0.08em] opacity-70">AI</span>{value}
    </span>
  );
}

/* ── feedback ───────────────────────────────────────────────────────────── */
export function Spinner({ className = '', size = 18 }) {
  return <Loader2 size={size} className={`animate-spin text-slate-400 ${className}`} />;
}

export function Loading({ label = 'Loading' }) {
  return (
    <div className="flex items-center gap-3 py-12 justify-center" role="status">
      <span className="flex gap-1">{[0, 1, 2].map(i => <span key={i} className="w-1.5 h-1.5 bg-slate-900 animate-blink" style={{ animationDelay: `${i * 0.2}s` }} />)}</span>
      <span className="eyebrow">{label}</span>
    </div>
  );
}

export function EmptyState({ icon: Icon = Info, title, description, action }) {
  return (
    <div className="text-center py-12 px-6">
      <span className="ticks inline-flex items-center justify-center w-12 h-12 rounded-xl border border-dashed border-slate-900/15 text-slate-400 bg-slate-50">
        <Icon size={18} strokeWidth={1.6} />
      </span>
      <p className="mt-4 text-[14px] font-medium text-slate-900">{title}</p>
      {description && <p className="mt-1 text-[13px] text-slate-500 max-w-sm mx-auto">{description}</p>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

export function Notice({ tone = 'info', children, onClose }) {
  const map = {
    info: ['bg-white border-slate-900/10 text-slate-700', Info, 'text-signal-500'],
    success: ['bg-emerald-50/70 border-emerald-700/15 text-emerald-900', CheckCircle2, 'text-emerald-600'],
    warning: ['bg-amber-50/80 border-amber-700/15 text-amber-900', AlertCircle, 'text-amber-600'],
    error: ['bg-rose-50/80 border-rose-700/15 text-rose-900', AlertCircle, 'text-rose-600'],
  };
  const [cls, Icon, iconCls] = map[tone] || map.info;
  return (
    <div className={`flex items-start gap-3 rounded-[12px] border px-4 py-3 text-[13px] leading-relaxed animate-fade-in ${cls}`} role={tone === 'error' ? 'alert' : 'status'}>
      <Icon size={16} className={`mt-[2px] shrink-0 ${iconCls}`} />
      <div className="flex-1 min-w-0">{children}</div>
      {onClose && <button type="button" onClick={onClose} className="opacity-50 hover:opacity-100 transition-opacity" aria-label="Dismiss"><X size={15} /></button>}
    </div>
  );
}

export function Tabs({ tabs, value, onChange }) {
  return (
    <div className="flex gap-6 border-b hairline overflow-x-auto" role="tablist">
      {tabs.map((t, i) => {
        const on = value === t.id;
        return (
          <button key={t.id} type="button" role="tab" aria-selected={on} onClick={() => onChange(t.id)}
            className={`relative py-3 text-[13px] font-medium whitespace-nowrap transition-colors ${on ? 'text-slate-950' : 'text-slate-500 hover:text-slate-900'}`}>
            <span className="font-mono text-[10px] text-slate-400 mr-1.5">{String(i + 1).padStart(2, '0')}</span>
            {t.label}
            {t.count != null && <sup className="font-mono text-[10px] ml-1 text-slate-400">{t.count}</sup>}
            <span className={`absolute left-0 right-0 -bottom-px h-[2px] bg-brand-500 origin-left transition-transform duration-300 ${on ? 'scale-x-100' : 'scale-x-0'}`} />
          </button>
        );
      })}
    </div>
  );
}

export function Modal({ open, title, onClose, children, footer, wide = false }) {
  const panel = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => { if (e.key === 'Escape') onClose?.(); };
    window.addEventListener('keydown', onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const first = panel.current?.querySelector('input, textarea, select, button:not([aria-label="Close"])');
    first?.focus?.();
    return () => { window.removeEventListener('keydown', onKey); document.body.style.overflow = prev; };
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-end sm:items-center justify-center p-0 sm:p-6" role="dialog" aria-modal="true" aria-label={title}>
      <div className="absolute inset-0 bg-slate-950/45 backdrop-blur-[3px] animate-fade-in" onClick={onClose} />
      <div ref={panel} className={`relative bg-white text-left w-full ${wide ? 'sm:max-w-2xl' : 'sm:max-w-lg'} rounded-t-[18px] sm:rounded-[18px] max-h-[92vh] flex flex-col animate-fade-up`}
        style={{ boxShadow: '0 30px 80px -20px rgba(11,11,10,.45), 0 0 0 1px rgba(11,11,10,.06)' }}>
        <header className="flex items-center justify-between px-6 pt-5 pb-4 border-b hairline">
          <div>
            <p className="eyebrow mb-1">Dialog</p>
            <h2 className="display text-[20px] text-slate-950">{title}</h2>
          </div>
          <button type="button" onClick={onClose} className="btn btn-ghost btn-sm w-8 px-0" aria-label="Close"><X size={16} /></button>
        </header>
        <div className="px-6 py-5 overflow-y-auto">{children}</div>
        {footer && <footer className="px-6 py-4 border-t hairline bg-slate-50/60 rounded-b-[18px] flex justify-end gap-2">{footer}</footer>}
      </div>
    </div>
  );
}

const AVATAR_TONES = ['bg-[#ffe3d5] text-[#b8390b]', 'bg-[#e3e9ff] text-[#3346a8]', 'bg-[#e6f0e4] text-[#2f6b3a]', 'bg-[#f3e8d4] text-[#8a5a12]', 'bg-[#ece6f6] text-[#5b3f91]'];
export function Avatar({ name, size = 'md' }) {
  const s = size === 'sm' ? 'w-7 h-7 text-[10.5px]' : size === 'lg' ? 'w-12 h-12 text-[15px]' : 'w-9 h-9 text-[12px]';
  const tone = AVATAR_TONES[[...(name || '?')].reduce((a, c) => a + c.charCodeAt(0), 0) % AVATAR_TONES.length];
  return <span className={`${s} ${tone} rounded-full font-semibold inline-flex items-center justify-center shrink-0 tracking-wide`}>{initials(name)}</span>;
}

/** Segmented meter: 20 ticks, filled to the value. */
export function ScoreBar({ value, max = 100 }) {
  const pct = Math.max(0, Math.min(100, (Number(value) / max) * 100));
  const color = pct >= 70 ? 'bg-emerald-500' : pct >= 45 ? 'bg-amber-500' : 'bg-rose-500';
  const filled = Math.round(pct / 5);
  return (
    <div className="flex gap-[3px] h-2" role="meter" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
      {Array.from({ length: 20 }, (_, i) => <span key={i} className={`flex-1 rounded-[1px] ${i < filled ? color : 'bg-slate-900/[0.07]'}`} />)}
    </div>
  );
}

/** Key/value row used in spec-sheet style detail panels. */
export function Spec({ label, children }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-2.5 border-b border-dashed border-slate-900/10 last:border-0">
      <dt className="eyebrow">{label}</dt>
      <dd className="text-[13px] text-slate-900 text-right min-w-0">{children}</dd>
    </div>
  );
}

/** Dark "instrument panel" of key numbers — the signature strip on each dashboard. */
export function InkStrip({ items, caption = 'Live pipeline', className = '' }) {
  return (
    <section className={`card-ink grain overflow-hidden mb-6 animate-fade-up ${className}`} style={{ animationDelay: '60ms' }}>
      <div className="absolute inset-0 bg-grid-ink opacity-70 pointer-events-none" />
      <div className="relative flex items-center justify-between px-5 h-10 border-b border-white/[0.07] font-mono text-[9.5px] uppercase tracking-[0.16em] text-cream/40">
        <span className="flex items-center gap-2"><span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />{caption}</span>
        <span className="hidden sm:inline">Updated {new Date().toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}</span>
      </div>
      <div className="relative grid grid-cols-2 md:grid-cols-[repeat(auto-fit,minmax(150px,1fr))]">
        {items.map((it, i) => {
          const Comp = it.onClick ? 'button' : 'div';
          return (
            <Comp key={it.label} type={it.onClick ? 'button' : undefined} onClick={it.onClick}
              className={`group relative text-left px-5 pt-4 pb-5 border-r border-b md:border-b-0 border-white/[0.07] last:border-r-0 ${it.onClick ? 'hover:bg-white/[0.035] transition-colors' : ''}`}>
              <span className={`absolute top-0 left-5 h-[2px] w-8 ${i === 0 ? 'bg-brand-500' : 'bg-white/10 group-hover:bg-white/30'} transition-colors`} />
              <span className="flex items-center justify-between font-mono text-[9.5px] uppercase tracking-[0.14em] text-cream/45">
                <span>{String(i + 1).padStart(2, '0')} {it.label}</span>
                {it.onClick && <ArrowUpRight size={12} className="opacity-0 group-hover:opacity-70 transition-opacity" />}
              </span>
              <span className="mt-4 block font-display text-[38px] leading-none tabular-nums text-cream">{it.value ?? '—'}</span>
              <span className="mt-2 block text-[11.5px] text-cream/45 truncate">{it.hint || ' '}</span>
            </Comp>
          );
        })}
      </div>
    </section>
  );
}
