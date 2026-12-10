import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, ArrowUpRight, ArrowLeft, Search, UploadCloud, FileText, Check, Mail, MessageSquare, X } from 'lucide-react';
import { api } from '../../lib/api';
import { Link } from '../../lib/router';
import { Notice, relativeTime } from '../../components/ui';
import { CopyLink } from '../../components/messages';
import { BrandMark, Constellation, Ruler, ScrollFillText, LiveClock, useReveal } from '../../components/visuals';

/* Public careers site. No account: browse roles, apply, hear back by email. */

function usePublicJobs() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => { api('/api/public/jobs').then(setData).catch(e => setError(e.message)); }, []);
  return { data, error };
}

function uniq(list) { return [...new Set(list.filter(Boolean))]; }

/* ── chrome ─────────────────────────────────────────────────────────────── */
export function PublicNav({ company, count, tone = 'dark' }) {
  const dark = tone === 'dark';
  const [scrolled, setScrolled] = useState(false);
  useEffect(() => {
    const on = () => setScrolled(window.scrollY > 24);
    on(); window.addEventListener('scroll', on, { passive: true });
    return () => window.removeEventListener('scroll', on);
  }, []);
  const base = dark ? 'text-cream' : 'text-slate-900';
  const bar = scrolled ? (dark ? 'bg-ink/80 backdrop-blur-md border-white/[0.07]' : 'bg-paper/85 backdrop-blur-md border-slate-900/[0.07]') : 'border-transparent';
  return (
    <header className={`fixed top-0 inset-x-0 z-40 border-b transition-colors duration-300 ${bar} ${base}`}>
      <div className="max-w-[1440px] mx-auto px-5 sm:px-8 h-16 flex items-center gap-6">
        <Link to="/careers" className="flex items-center gap-3 shrink-0">
          <BrandMark size={26} tone={dark ? 'dark' : 'light'} />
          <span className="font-display text-title font-medium tracking-[-0.01em]">{company || 'Careers'}</span>
          <span className={`eyebrow hidden sm:inline ${dark ? 'text-cream/60' : 'text-slate-500'}`}>Careers</span>
        </Link>
        <nav className={`hidden md:flex items-center gap-8 mx-auto text-ui font-medium ${dark ? 'text-cream/60' : 'text-slate-600'}`}>
          <a href="/careers#roles" className="underline-grow hover:opacity-100">Open roles{count != null && <span className={`count ml-2 ${dark ? 'bg-white/10 text-cream' : ''}`}>{count}</span>}</a>
          <a href="/careers#process" className="underline-grow">How we hire</a>
          <a href="/careers#principles" className="underline-grow">Principles</a>
        </nav>
        <div className="ml-auto md:ml-0 flex items-center gap-3">
          <Link to="/login" className={`hidden sm:inline text-ui font-medium ${dark ? 'text-cream/60 hover:text-cream' : 'text-slate-600 hover:text-slate-900'} transition-colors`}>Staff</Link>
          <a href="/careers#roles" className={`h-9 px-4 inline-flex items-center gap-2 border text-ui font-medium transition-colors ${dark ? 'border-cream/25 hover:bg-cream hover:text-ink' : 'border-slate-900/20 hover:bg-ink hover:text-cream'}`}>
            Apply <ArrowRight size={13} />
          </a>
        </div>
      </div>
    </header>
  );
}

export function Footer({ company }) {
  return (
    <footer className="relative bg-ink text-cream overflow-hidden grain">
      <div className="absolute inset-0 bg-grid-ink opacity-60" />
      <div className="relative max-w-[1440px] mx-auto px-5 sm:px-8 pt-16 pb-8">
        <div className="grid md:grid-cols-4 gap-10 pb-14 border-b border-white/[0.08]">
          <div className="md:col-span-2">
            <p className="eyebrow text-cream/60">Equal opportunity</p>
            <p className="mt-4 text-body leading-relaxed text-cream/80 max-w-md">
              {company} is an equal opportunity employer. We consider every qualified applicant without regard to race, religion, gender, sexual orientation, age, disability or any other protected characteristic.
            </p>
          </div>
          <div>
            <p className="eyebrow text-cream/60">Explore</p>
            <ul className="mt-4 space-y-2 text-ui text-cream/80">
              <li><a href="/careers#roles" className="hover:text-cream">Open roles</a></li>
              <li><a href="/careers#process" className="hover:text-cream">How we hire</a></li>
              <li><a href="/careers#principles" className="hover:text-cream">Principles</a></li>
              <li><Link to="/contact" className="hover:text-cream">Contact us</Link></li>
              <li><Link to="/contact?topic=technical" className="hover:text-cream">Report a problem with this site</Link></li>
            </ul>
          </div>
          <div>
            <p className="eyebrow text-cream/60">Local time</p>
            <LiveClock className="mt-4 block text-ui text-cream/80" />
            <Link to="/login" className="mt-6 inline-block text-ui font-medium text-cream/60 hover:text-cream">Staff sign in ↗</Link>
          </div>
        </div>
        <p className="display text-[18vw] lg:text-[240px] leading-[0.82] text-cream/[0.07] mt-10 select-none" aria-hidden="true">{company || 'Careers'}</p>
        <div className="flex flex-wrap justify-between gap-3 mt-6 text-caption text-cream/60">
          <span>© {new Date().getFullYear()} {company}</span>
          <span>Applications are reviewed by people</span>
        </div>
      </div>
    </footer>
  );
}

/* ── careers home ───────────────────────────────────────────────────────── */
const PROCESS = [
  ['Apply', 'Send your resume and a few details. No account, no cover-letter essay. You get a confirmation by email straight away.'],
  ['Review', 'A recruiter reads your application against the role. Automated screening helps them prioritise; a person makes the call.'],
  ['Interview', 'A structured, voice-based interview from your browser at a time that suits you. Same questions framework for everyone.'],
  ['Decision', 'The hiring manager reviews the full conversation and decides. You hear back by email either way.'],
];

function Hero({ company, jobs }) {
  const teams = uniq(jobs.map(j => j.department)).length;
  const places = uniq(jobs.map(j => j.location)).length;
  const remote = jobs.filter(j => j.workplace === 'Remote' || j.workplace === 'Hybrid').length;
  const flags = jobs.slice(0, 5).map(j => j.title.toUpperCase().slice(0, 30));
  return (
    <section className="relative min-h-[100svh] bg-ink text-cream overflow-hidden grain flex flex-col">
      <div className="absolute inset-0 bg-grid-ink" />
      <div className="absolute inset-y-0 right-0 w-full lg:w-[62%]">
        <Constellation points={1500} flags={flags.length ? flags : ['OPEN · ROLES', 'TEAM · GROWING']} />
      </div>
      <div className="absolute inset-0 bg-gradient-to-r from-ink via-ink/70 lg:via-ink/30 to-transparent pointer-events-none" />
      <Ruler count={18} className="hidden md:flex absolute left-5 top-28 bottom-36 text-cream/60" />

      <div className="relative z-10 max-w-[1440px] w-full mx-auto px-5 sm:px-8 md:pl-16 pt-24 flex justify-between text-caption text-cream/60">
        <span>{company} / Careers<br /><span className="text-cream/60">{jobs.length} open {jobs.length === 1 ? 'role' : 'roles'}</span></span>
        <span className="hidden sm:block text-right">Drag to orbit<br /><span className="text-cream/60">Each node, a person</span></span>
      </div>

      <div className="relative z-10 max-w-[1440px] w-full mx-auto px-5 sm:px-8 md:pl-16 my-auto py-16 pointer-events-none">
        <p className="eyebrow text-signal-300 animate-fade-up">Join / Build / Grow</p>
        <h1 className="display mt-6 text-display-s sm:text-display-l lg:text-display-xl max-w-[880px] animate-fade-up" style={{ animationDelay: '80ms' }}>
          Do the best work<br /><span className="text-cream/60">of your career.</span>
        </h1>
        <p className="mt-7 max-w-[440px] text-title leading-relaxed text-cream/80 animate-fade-up" style={{ animationDelay: '160ms' }}>
          We're building a team of people who care about the craft. Browse open roles and apply in minutes. No account needed, and you'll hear back from us by email at every step.
        </p>
        <div className="mt-10 flex flex-wrap items-center gap-6 pointer-events-auto animate-fade-up" style={{ animationDelay: '240ms' }}>
          <a href="#roles" className="cta"><span>See open roles</span><span><ArrowRight size={16} /></span></a>
          <a href="#process" className="text-ui font-medium text-cream/80 hover:text-cream inline-flex items-center gap-2 underline-grow">How we hire <ArrowUpRight size={13} /></a>
        </div>
      </div>

      <div className="relative z-10 border-t border-white/[0.08] bg-ink/60 backdrop-blur-sm">
        <div className="max-w-[1440px] mx-auto grid grid-cols-2 lg:grid-cols-[repeat(4,minmax(0,1fr))_2fr]">
          {[['Open roles', jobs.length], ['Teams hiring', teams], ['Locations', places], ['Remote / hybrid', remote]].map(([k, v]) => (
            <div key={k} className="px-5 sm:px-8 py-5 border-r border-b lg:border-b-0 border-white/[0.08]">
              <p className="eyebrow text-cream/60">{k}</p>
              <p className="stat mt-1.5 text-heading text-cream">{v}</p>
            </div>
          ))}
          <div className="col-span-2 lg:col-span-1 hidden sm:grid grid-cols-4">
            {PROCESS.map(([step], i) => (
              <a key={step} href="#process" className={`px-4 xl:px-5 py-5 border-r border-white/[0.08] last:border-r-0 text-ui font-medium whitespace-nowrap transition-colors hover:bg-white/[0.04] ${i === 0 ? 'text-cream' : 'text-cream/60'}`}>
                <span className={`block h-px mb-4 ${i === 0 ? 'bg-brand-500' : 'bg-white/10'}`} />{i + 1}. {step}
              </a>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}

const MANIFESTO = "We hire for what you can do, not where you've been. Every application is read by a person, every candidate hears back, and every interview is the same fair, structured conversation. Then we decide together, and we tell you why.";

function Manifesto() {
  return (
    <section id="principles" className="relative bg-ink text-cream overflow-hidden">
      <div className="max-w-[1440px] mx-auto px-5 sm:px-8 md:pl-16 py-28 lg:py-40 grid lg:grid-cols-[220px_1fr] gap-10">
        <div className="eyebrow text-cream/60">
          Principles
        </div>
        <div className="relative pl-6 border-l border-white/[0.12]">
          <span className="absolute -left-px top-0 h-16 w-px bg-brand-500" />
          <ScrollFillText className="display text-page sm:text-display-s lg:text-display-m leading-[1.08] max-w-[980px]"
            text={MANIFESTO} />
        </div>
      </div>
    </section>
  );
}

function Process() {
  return (
    <section id="process" className="relative bg-paper scroll-mt-16">
      <div className="max-w-[1440px] mx-auto px-5 sm:px-8 py-24 lg:py-32">
        <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-6 mb-14 reveal">
          <div>
            <p className="eyebrow">How we hire</p>
            <h2 className="display text-page-lg sm:text-display-m mt-4 text-slate-950">Four steps.<br /><span className="text-slate-500">No black box.</span></h2>
          </div>
          <p className="max-w-sm text-body text-slate-600">Most people hear back within days. You'll always know where your application stands, because every update arrives in your inbox.</p>
        </div>
        <ol className="grid sm:grid-cols-2 lg:grid-cols-4 border-t border-slate-900/15">
          {PROCESS.map(([title, text], i) => (
            <li key={title} className="reveal relative py-8 pr-6 lg:pr-8 lg:border-r last:border-r-0 border-b lg:border-b-0 border-slate-900/10 lg:[&:not(:first-child)]:pl-8" style={{ transitionDelay: `${i * 90}ms` }}>
              <span className="absolute -top-px left-0 h-[2px] w-10 bg-brand-500" />
              <p className="eyebrow">Step {i + 1}</p>
              <h3 className="display text-page mt-10 text-slate-950">{title}</h3>
              <p className="mt-3 text-body leading-relaxed text-slate-600">{text}</p>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

function Roles({ data, error }) {
  const [q, setQ] = useState('');
  const [team, setTeam] = useState('');
  const [workplace, setWorkplace] = useState('');
  const jobs = useMemo(() => data?.jobs || [], [data]);
  const teams = uniq(jobs.map(j => j.department));
  const list = useMemo(() => jobs.filter(j =>
    (!team || j.department === team) && (!workplace || j.workplace === workplace) &&
    (!q || `${j.title} ${j.department} ${j.location}`.toLowerCase().includes(q.toLowerCase()))), [jobs, q, team, workplace]);

  return (
    <section id="roles" className="relative bg-paper border-t border-slate-900/10 scroll-mt-16">
      <div className="max-w-[1440px] mx-auto px-5 sm:px-8 py-24 lg:py-32">
        <div className="grid lg:grid-cols-[1fr_auto] gap-8 items-end mb-10 reveal">
          <div>
            <p className="eyebrow">Now hiring</p>
            <h2 className="display text-page-lg sm:text-display-m mt-4 text-slate-950">Open roles<span className="count ml-3 h-8 min-w-8 px-2.5 text-title align-middle">{jobs.length}</span></h2>
          </div>
          <label className="relative w-full lg:w-[340px]">
            <span className="sr-only">Search roles</span>
            <Search size={15} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-slate-500" />
            <input className="input h-11 pl-10 bg-white/70" placeholder="Search title, team or city" value={q} onChange={e => setQ(e.target.value)} />
          </label>
        </div>

        <div className="flex flex-wrap gap-2 mb-8 reveal">
          <button type="button" className="chip" aria-pressed={!team} onClick={() => setTeam('')}>All teams</button>
          {teams.map(t => <button key={t} type="button" className="chip" aria-pressed={team === t} onClick={() => setTeam(team === t ? '' : t)}>{t}</button>)}
          <span className="w-px h-7 bg-slate-900/10 mx-1" />
          {['Remote', 'Hybrid', 'On-site'].map(w => <button key={w} type="button" className="chip" aria-pressed={workplace === w} onClick={() => setWorkplace(workplace === w ? '' : w)}>{w}</button>)}
        </div>

        {error && <Notice tone="error">{error}</Notice>}
        {!data && !error && <div className="py-16 eyebrow text-center">Loading roles</div>}
        {data && (
          <div className="border-t border-slate-900/15">
            <div className="hidden md:grid grid-cols-[1fr_180px_180px_140px_48px] gap-4 py-3 border-b border-slate-900/10 text-caption font-medium text-slate-600">
              <span>Role</span><span>Team</span><span>Location</span><span>Type</span><span />
            </div>
            {list.length === 0 ? (
              <div className="py-20 text-center">
                <p className="display text-page text-slate-950">{jobs.length ? 'Nothing matches that search.' : 'No open roles right now.'}</p>
                <p className="mt-2 text-slate-600">{jobs.length ? 'Try another team or clear the filters.' : 'New roles are posted here first. Check back soon.'}</p>
              </div>
            ) : (
              <ul>
                {list.map((job, i) => (
                  <li key={job.id} className="reveal" style={{ transitionDelay: `${Math.min(i, 8) * 50}ms` }}>
                    <Link to={`/careers/${job.slug}`}
                      className="group relative grid grid-cols-[1fr_32px] md:grid-cols-[1fr_180px_180px_140px_48px] gap-4 items-center py-6 md:py-7 border-b border-slate-900/10 overflow-hidden">
                      <span className="absolute inset-0 bg-ink origin-bottom scale-y-0 group-hover:scale-y-100 transition-transform duration-500 ease-[cubic-bezier(.16,1,.3,1)]" />
                      <span className="relative min-w-0">
                        <span className="display block text-heading md:text-page text-slate-950 group-hover:text-cream transition-colors truncate">{job.title}</span>
                        <span className="md:hidden block mt-1 text-caption text-slate-600 group-hover:text-cream/80">{[job.department, job.location, job.workplace].filter(Boolean).join(' · ')}</span>
                      </span>
                      <span className="relative hidden md:block text-ui text-slate-600 group-hover:text-cream transition-colors">{job.department || '—'}</span>
                      <span className="relative hidden md:block text-ui text-slate-600 group-hover:text-cream transition-colors">{job.location || '—'}{job.workplace && <span className="block text-caption text-slate-500 group-hover:text-cream/80 mt-0.5">{job.workplace}</span>}</span>
                      <span className="relative hidden md:block text-ui text-slate-600 group-hover:text-cream/80 transition-colors">{job.employment_type}</span>
                      <span className="relative flex justify-end">
                        <span className="w-9 h-9 inline-flex items-center justify-center border border-slate-900/15 group-hover:border-brand-500 group-hover:bg-brand-500 text-slate-900 group-hover:text-white transition-colors">
                          <ArrowUpRight size={16} className="transition-transform duration-300 group-hover:rotate-45" />
                        </span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

export function CareersPage() {
  const { data, error } = usePublicJobs();
  const company = data?.company_name || '';
  const root = useReveal();
  useEffect(() => { document.title = company ? `Careers at ${company}` : 'Careers'; }, [company]);
  return (
    <div ref={root} className="bg-paper">
      <PublicNav company={company} count={data?.jobs?.length} />
      <Hero company={company || 'Careers'} jobs={data?.jobs || []} />
      <Manifesto />
      <Process />
      <Roles data={data} error={error} />
      <Footer company={company} />
    </div>
  );
}

/* ── job post ───────────────────────────────────────────────────────────── */
function TextBlock({ text }) {
  const blocks = [];
  let list = null;
  (text || '').split('\n').forEach(line => {
    const t = line.trim();
    if (/^[-•*]\s+/.test(t)) {
      if (!list) { list = []; blocks.push({ list }); }
      list.push(t.replace(/^[-•*]\s+/, ''));
    } else {
      list = null;
      if (t) blocks.push({ p: t });
    }
  });
  return (
    <div className="space-y-5 text-title leading-[1.75] text-slate-700">
      {blocks.map((b, i) => b.list
        ? (
          <ul key={i} className="divide-y divide-dashed divide-slate-900/10 border-y border-dashed border-slate-900/10">
            {b.list.map((li, j) => (
              <li key={j} className="flex gap-5 py-3">
                <span className="mt-[11px] w-1.5 h-1.5 bg-brand-500 shrink-0" aria-hidden="true" />
                <span>{li}</span>
              </li>
            ))}
          </ul>
        )
        : (/^[A-Z][^.!?]{0,60}:?$/.test(b.p) && b.p.length < 60
          ? <h3 key={i} className="eyebrow text-slate-900 pt-6">{b.p.replace(/:$/, '')}</h3>
          : <p key={i}>{b.p}</p>))}
    </div>
  );
}

const ACCEPT = '.pdf,.docx,.txt';
const MAX_BYTES = 3 * 1024 * 1024;

function readAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result);
    r.onerror = () => reject(new Error('Could not read the file.'));
    r.readAsDataURL(file);
  });
}

export function Field({ id, label, optional, children }) {
  return (
    <div>
      <label htmlFor={id} className="label">{label}{optional && <span className="normal-case font-normal tracking-normal font-sans text-slate-500"> · optional</span>}</label>
      {children}
    </div>
  );
}

function ApplyForm({ job, questions = [], onDone }) {
  const [form, setForm] = useState({ name: '', email: '', phone: '', location: '', linkedin_url: '', portfolio_url: '', cover_letter: '', consent: false, website: '', self_id: {} });
  const [file, setFile] = useState(null);
  const [drag, setDrag] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const inputRef = useRef(null);
  const set = (k) => (e) => setForm(f => ({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value }));

  const pick = (f) => {
    setError('');
    if (!f) return;
    if (!/\.(pdf|docx|txt)$/i.test(f.name)) return setError('Upload your resume as a PDF, Word (.docx) or text file.');
    if (f.size > MAX_BYTES) return setError('Your resume is larger than 3 MB. Please upload a smaller file.');
    setFile(f);
  };

  const submit = async (e) => {
    e.preventDefault();
    setError('');
    if (form.name.trim().length < 2) return setError('Enter your full name.');
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email.trim())) return setError('Enter a valid email address.');
    if (!file) return setError('Attach your resume.');
    if (!form.consent) return setError('Please agree to the privacy notice so we can process your application.');
    setBusy(true);
    try {
      const content = await readAsDataUrl(file);
      const source = new URLSearchParams(window.location.search).get('source') || 'direct';
      const res = await api(`/api/public/jobs/${job.slug}/apply`, { method: 'POST', body: { ...form, source, resume: { file_name: file.name, content } } });
      onDone({ ...res, email: form.email.trim() });
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };

  return (
    <form onSubmit={submit} className="grid lg:grid-cols-2 gap-x-6 gap-y-5" noValidate>
      <Field id="a-name" label="Full name"><input id="a-name" className="input h-11" autoComplete="name" value={form.name} onChange={set('name')} /></Field>
      <Field id="a-email" label="Email"><input id="a-email" type="email" className="input h-11" autoComplete="email" value={form.email} onChange={set('email')} /></Field>
      <Field id="a-phone" label="Phone" optional><input id="a-phone" type="tel" className="input h-11" autoComplete="tel" value={form.phone} onChange={set('phone')} /></Field>
      <Field id="a-loc" label="Current location" optional><input id="a-loc" className="input h-11" placeholder="City, country" value={form.location} onChange={set('location')} /></Field>
      <Field id="a-li" label="LinkedIn" optional><input id="a-li" className="input h-11" placeholder="linkedin.com/in/…" value={form.linkedin_url} onChange={set('linkedin_url')} /></Field>
      <Field id="a-pf" label="Portfolio or GitHub" optional><input id="a-pf" className="input h-11" placeholder="https://…" value={form.portfolio_url} onChange={set('portfolio_url')} /></Field>

      <div className="lg:col-span-2">
        <p className="label">Resume</p>
        {file ? (
          <div className="flex items-center gap-4 border border-slate-900/15 bg-white px-4 h-16 rounded-[12px] animate-fade-in">
            <span className="w-9 h-9 inline-flex items-center justify-center bg-ink text-cream rounded-md"><FileText size={16} /></span>
            <span className="flex-1 min-w-0">
              <span className="block truncate text-body text-slate-900">{file.name}</span>
              <span className="block text-caption text-slate-500">{(file.size / 1024).toFixed(0)} KB · ready</span>
            </span>
            <button type="button" className="btn btn-ghost btn-sm w-8 px-0" onClick={() => setFile(null)} aria-label="Remove file"><X size={15} /></button>
          </div>
        ) : (
          <button type="button" onClick={() => inputRef.current?.click()}
            onDragOver={e => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
            onDrop={e => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files?.[0]); }}
            className={`ticks w-full rounded-[12px] border border-dashed px-6 py-9 text-center transition-colors text-slate-900 ${drag ? 'border-brand-500 bg-brand-50' : 'border-slate-900/20 bg-white/60 hover:border-slate-900/40 hover:bg-white'}`}>
            <UploadCloud size={22} strokeWidth={1.5} className="mx-auto text-slate-500" />
            <span className="mt-3 block text-body font-medium">Drop your resume here, or browse</span>
            <span className="mt-1 block text-caption text-slate-500">PDF · DOCX · TXT — up to 3 MB</span>
          </button>
        )}
        <input ref={inputRef} type="file" accept={ACCEPT} className="hidden" onChange={e => pick(e.target.files?.[0])} />
      </div>

      <div className="lg:col-span-2">
        <Field id="a-cl" label="Anything you'd like us to know?" optional>
          <textarea id="a-cl" rows={4} className="input" placeholder="A short note about why this role interests you." value={form.cover_letter} onChange={set('cover_letter')} />
        </Field>
      </div>

      {questions.length > 0 && (
        <fieldset className="lg:col-span-2 rounded-[12px] border border-slate-900/10 bg-white/60 px-5 pt-3 pb-5">
          <legend className="px-1.5 text-ui font-medium text-slate-800">About you <span className="font-normal text-slate-500">· optional</span></legend>
          <p className="text-ui leading-relaxed text-slate-600">
            We ask these questions only to check that our hiring is fair to every group. Your answers are kept apart from your application:
            the people who review it never see them, they are never used to assess you, and we only ever look at totals for groups of people.
          </p>
          <div className="mt-4 grid sm:grid-cols-2 gap-x-6 gap-y-4">
            {questions.map(q => (
              <div key={q.id}>
                <label htmlFor={`a-self-${q.id}`} className="label">{q.label}</label>
                <select id={`a-self-${q.id}`} className="input h-11" value={form.self_id[q.id] || ''}
                  onChange={e => setForm(f => ({ ...f, self_id: { ...f.self_id, [q.id]: e.target.value } }))}>
                  <option value="">Prefer not to say</option>
                  {q.options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
                </select>
              </div>
            ))}
          </div>
        </fieldset>
      )}

      <div className="hidden" aria-hidden="true"><label>Website<input tabIndex={-1} autoComplete="off" value={form.website} onChange={set('website')} /></label></div>

      <label className="lg:col-span-2 flex items-start gap-3 text-ui leading-relaxed text-slate-600 cursor-pointer">
        <input type="checkbox" className="mt-[3px] h-4 w-4 shrink-0" checked={form.consent} onChange={set('consent')} />
        <span>I agree that my details and resume may be stored and used to assess my application, including automated screening that our recruiters review, and that I'll be contacted by email about it.</span>
      </label>

      {error && <div className="lg:col-span-2"><Notice tone="error">{error}</Notice></div>}
      <div className="lg:col-span-2 flex flex-wrap items-center justify-between gap-4 pt-2">
        <span className="text-caption text-slate-500">Takes about 3 minutes · No account</span>
        <button type="submit" disabled={busy} className="cta cta-dark disabled:opacity-60">
          <span>{busy ? 'Submitting' : 'Submit application'}</span><span>{busy ? <span className="w-2 h-2 bg-white animate-blink" /> : <ArrowRight size={16} />}</span>
        </button>
      </div>
    </form>
  );
}

function Submitted({ job, result }) {
  const emailed = result.email_status === 'sent';
  // It replaces a long form: bring it into view, and move the focus to it for screen readers.
  const top = useRef(null);
  useEffect(() => {
    top.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    top.current?.focus({ preventScroll: true });
  }, []);
  return (
    <div ref={top} tabIndex={-1} className="text-center py-10 animate-fade-up scroll-mt-24 outline-none">
      <svg width="64" height="64" viewBox="0 0 64 64" className="mx-auto" aria-hidden="true">
        <rect x="1" y="1" width="62" height="62" fill="none" stroke="currentColor" className="text-slate-900/15" />
        <path d="M20 33l8 8 16-18" fill="none" stroke="#e14a12" strokeWidth="3" pathLength="1" strokeDasharray="1" style={{ animation: 'draw .7s .15s var(--ease-out-expo) both' }} />
      </svg>
      <p className="eyebrow mt-6">Application received</p>
      <h3 className="display text-page-lg mt-3 text-slate-950">Thank you. We've got it.</h3>
      <p className="mt-4 text-title text-slate-600 max-w-md mx-auto">Your application for <span className="text-slate-900 font-medium">{job.title}</span> is with our team.{emailed && <> A confirmation is on its way to <span className="text-slate-900 font-medium">{result.email}</span>.</>}</p>
      {result.messages_path && (
        <div className="mt-8 mx-auto max-w-lg text-left rounded-[12px] border border-slate-900/10 bg-white px-5 py-4">
          <p className="flex items-center gap-2 text-ui font-medium text-slate-900"><MessageSquare size={15} className="text-slate-500" />Your private page for this application</p>
          <p className="mt-1 text-ui text-slate-600">Ask a question, ask for an adjustment, or withdraw. Our replies appear there{emailed ? ', and we email you too' : ''}. Keep the link: anyone who has it can open the page.</p>
          <div className="mt-3"><CopyLink path={result.messages_path} /></div>
        </div>
      )}
      <p className="mt-6 inline-flex items-start gap-2.5 text-left text-ui text-slate-600 bg-white border border-slate-900/10 rounded-[12px] px-4 py-3 max-w-md">
        <Mail size={15} className="mt-0.5 text-slate-500 shrink-0" />Updates about your application, including any interview invitation, come to {result.email}. Check your spam folder too.
      </p>
      <div className="mt-8 flex flex-wrap justify-center gap-3">
        {result.messages_path && <Link to={result.messages_path} className="btn btn-primary">Open my private page</Link>}
        <Link to="/careers#roles" className="btn btn-secondary">See other roles</Link>
      </div>
    </div>
  );
}

export function JobPostPage({ slug }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [submitted, setSubmitted] = useState(null);
  const root = useReveal();
  useEffect(() => { api(`/api/public/jobs/${encodeURIComponent(slug)}`).then(setData).catch(e => setError(e.message)); }, [slug]);
  const job = data?.job;
  const company = data?.company_name || '';
  useEffect(() => { if (job) document.title = `${job.title} · ${company}`; }, [job, company]);

  return (
    <div ref={root} className="bg-paper min-h-screen">
      <PublicNav company={company} tone="light" />
      {error && (
        <div className="pt-40 pb-32 px-5 text-center">
          <p className="eyebrow">Error / 404</p>
          <h1 className="display text-display-s mt-4 text-slate-950">This role isn't open any more.</h1>
          <p className="mt-3 text-slate-600">{error}</p>
          <Link to="/careers#roles" className="btn btn-primary mt-8">See open roles</Link>
        </div>
      )}
      {!data && !error && <div className="pt-48 eyebrow text-center">Loading role</div>}
      {job && (
        <>
          <section className="relative pt-28 pb-14 border-b border-slate-900/10 overflow-hidden">
            <div className="absolute inset-0 bg-grid opacity-60 [mask-image:linear-gradient(to_bottom,black,transparent)]" />
            <div className="relative max-w-[1440px] mx-auto px-5 sm:px-8">
              <Link to="/careers#roles" className="inline-flex items-center gap-2 text-ui font-medium text-slate-600 hover:text-slate-900"><ArrowLeft size={13} /> All roles</Link>
              <p className="eyebrow mt-10">{job.department || 'Role'} / {job.employment_type}</p>
              <h1 className="display text-display-s sm:text-display-l lg:text-display-xl mt-5 text-slate-950 max-w-[1100px] animate-fade-up">{job.title}</h1>
              {job.summary && <p className="mt-6 text-heading leading-relaxed text-slate-600 max-w-[720px] animate-fade-up" style={{ animationDelay: '80ms' }}>{job.summary}</p>}
              <dl className="mt-12 grid grid-cols-2 md:grid-cols-5 border-t border-slate-900/15">
                {[['Location', job.location], ['Workplace', job.workplace], ['Type', job.employment_type], ['Team', job.department], ['Posted', job.published_at ? relativeTime(job.published_at) : '—']]
                  .map(([k, v]) => (
                    <div key={k} className="py-4 pr-4 border-b md:border-b-0 border-slate-900/10 md:border-r last:border-r-0 md:[&:not(:first-child)]:pl-5">
                      <dt className="eyebrow">{k}</dt>
                      <dd className="mt-1.5 text-body text-slate-900">{v || '—'}</dd>
                    </div>
                  ))}
              </dl>
            </div>
          </section>

          <section className="max-w-[1440px] mx-auto px-5 sm:px-8 py-16 lg:py-20 grid lg:grid-cols-[1fr_360px] gap-14">
            <article className="max-w-[760px] reveal">
              <p className="eyebrow mb-6">The role</p>
              <TextBlock text={job.description} />
              {job.requirements && (
                <>
                  <p className="eyebrow mt-14 mb-6">What we're looking for</p>
                  <TextBlock text={job.requirements} />
                </>
              )}
            </article>
            <aside className="lg:sticky lg:top-24 h-fit">
              <div className="card-ink p-6 grain overflow-hidden">
                <p className="text-caption text-cream/60">Apply / {job.title}</p>
                <p className="display text-page mt-4">Interested?</p>
                <p className="mt-2 text-ui text-cream/60 leading-relaxed">Apply in about three minutes. You'll get a confirmation email right away, and every update after that.</p>
                {job.salary_range && <p className="mt-5 pt-4 border-t border-white/10 flex justify-between text-ui"><span className="eyebrow text-cream/60">Salary</span><span>{job.salary_range}</span></p>}
                <a href="#apply" className="cta mt-6 w-full"><span className="flex-1">Apply now</span><span><ArrowRight size={16} /></span></a>
              </div>
              <ul className="mt-5 space-y-2.5 text-ui text-slate-600 px-1">
                {['No account needed', 'Resume + a few details', 'Updates by email at every step'].map(t => <li key={t} className="flex items-center gap-2.5"><Check size={13} className="text-brand-600" />{t}</li>)}
              </ul>
              <div className="mt-5 pt-4 border-t border-slate-900/10 px-1 space-y-2 text-ui">
                <p className="text-slate-600">Need an adjustment to apply or interview? <Link to={`/contact?topic=adjustment&job=${encodeURIComponent(job.slug)}`} className="link text-slate-900 font-medium">Tell us</Link></p>
                <p className="text-slate-600">A question about this role? <Link to={`/contact?topic=question&job=${encodeURIComponent(job.slug)}`} className="link text-slate-900 font-medium">Ask the hiring team</Link></p>
              </div>
            </aside>
          </section>

          <section id="apply" className="border-t border-slate-900/10 bg-white/50 scroll-mt-16">
            <div className="max-w-[1440px] mx-auto px-5 sm:px-8 py-16 lg:py-24 grid lg:grid-cols-[360px_1fr] gap-14">
              <div className="reveal">
                <p className="eyebrow">Application</p>
                <h2 className="display text-display-s sm:text-display-m mt-4 text-slate-950">Apply for<br /><span className="text-slate-500">{job.title}</span></h2>
                <p className="mt-5 text-body text-slate-600 max-w-xs">Fields marked optional can be skipped. Your resume is all we really need.</p>
              </div>
              <div className="max-w-[820px]">{submitted ? <Submitted job={job} result={submitted} /> : <ApplyForm job={job} questions={data.self_id_questions || []} onDone={setSubmitted} />}</div>
            </div>
          </section>
        </>
      )}
      <Footer company={company} />
    </div>
  );
}
