import React, { useEffect, useState } from 'react';
import { Play, ShieldCheck, Code2, Hammer, Shuffle } from 'lucide-react';
import { api } from '../../lib/api';
import { navigate } from '../../lib/router';
import { useAuth } from '../../lib/auth';
import { PageHeader, Card, Loading, Notice, Pill, Spinner } from '../../components/ui';

/* The coding tasks candidates work in during the Fix and Build stages, and a way to try one exactly as a
   candidate would (same workspace, tickets and tests): the bug tickets, or the feature on its own.
   Each Fix ticket has variants (hand-written or made by Bug Forge, scripts/bug_forge.py); every interview
   gets one proved set of them (a ladder). Root causes are never shown here. */

function Difficulty({ level }) {
  return <span className="inline-flex gap-0.5" title={`Difficulty ${level} of 3`}>{[1, 2, 3].map(i => <span key={i} className={`w-1.5 h-1.5 rounded-full ${i <= level ? 'bg-brand-500' : 'bg-slate-200'}`} />)}</span>;
}

const pct = x => `${Math.round(x * 100)}%`;

// A bug's difficulty as interviews have shown it (the calibration), or as declared until then.
const levelOf = b => b.solves?.difficulty || b.difficulty;

function BugRow({ b }) {
  const s = b.solves;
  const moved = levelOf(b) !== b.difficulty;
  return (
    <li className={`flex items-start gap-3 text-[13px] ${s?.retired || !b.validated ? 'opacity-60' : ''}`}>
      <span className="flex-1 min-w-0 text-slate-800">{b.ticket_title}
        <span className="block text-[11.5px] text-slate-500">
          {b.source === 'forge' ? 'Bug Forge' : 'Written by hand'}
          {b.validated ? ` · in ${b.in_ladders} ${b.in_ladders === 1 ? 'set' : 'sets'}`
            : b.proved ? ' · validated, but it fits no set with the other tickets, so not used' : ' · not validated, not used'}
          {s ? ` · fixed in ${s.solved} of ${s.attempts} interviews (${pct(s.rate)})` : ''}
          {moved ? ` · plays like difficulty ${levelOf(b)} (first estimate ${b.difficulty})` : ''}
        </span>
        {s?.retired && <span className="block text-[11.5px] text-amber-700">Retired: {s.reason}</span>}
      </span>
      <Difficulty level={levelOf(b)} />
    </li>
  );
}

/* The Fix tickets in order, each with the variants an interview can draw for it (a ticket's place sets
   its difficulty), then any bug that fits no ticket. */
function Tickets({ t }) {
  const slots = t.slots?.length ? t.slots : [...new Set(t.bugs.map(levelOf))].sort();
  const order = (a, b) => (b.base - a.base) || (b.validated - a.validated) || a.ticket_title.localeCompare(b.ticket_title);
  const shown = new Set();
  const groups = slots.map((level, i) => {
    const first = slots.indexOf(level);
    if (first !== i) return { n: i + 1, level, same: first + 1, bugs: [] };
    const bugs = t.bugs.filter(b => levelOf(b) === level).sort(order);
    bugs.forEach(b => shown.add(b.id));
    return { n: i + 1, level, bugs };
  });
  const other = t.bugs.filter(b => !shown.has(b.id));
  const note = 'normal-case font-normal tracking-normal';
  return (
    <div className="mt-4 space-y-4">
      {groups.map(g => (
        <div key={g.n}>
          <p className="text-[11.5px] font-semibold uppercase tracking-wide text-slate-500">Ticket {g.n} · difficulty {g.level}
            {g.bugs.length > 1 && <span className={note}> · {g.bugs.length} variants</span>}
            {g.same && <span className={note}> · drawn from the same variants as ticket {g.same}</span>}</p>
          <ol className="mt-1.5 space-y-2">{g.bugs.map(b => <BugRow key={b.id} b={b} />)}</ol>
        </div>
      ))}
      {other.length > 0 && (
        <div>
          <p className="text-[11.5px] font-semibold uppercase tracking-wide text-slate-500">Other bugs</p>
          <ol className="mt-1.5 space-y-2">{other.sort((a, b) => levelOf(a) - levelOf(b)).map(b => <BugRow key={b.id} b={b} />)}</ol>
        </div>
      )}
    </div>
  );
}

export default function TasksPage() {
  const { user } = useAuth();
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [opening, setOpening] = useState(null);
  const [aiPolicy, setAiPolicy] = useState('pair');
  useEffect(() => { api('/api/tasks').then(setData).catch(e => setError(e.message)); }, []);

  const tryTask = async (id, stage = 'fix') => {
    setOpening(`${id}:${stage}`); setError('');
    try {
      const d = await api(`/api/tasks/${id}/practice`, { method: 'POST', body: { ai_policy: aiPolicy, stage } });
      navigate(`/practice/${d.id}`);
    } catch (e) { setError(e.message); setOpening(null); }
  };

  if (!data) return error ? <Notice tone="error">{error}</Notice> : <Loading />;
  return (
    <>
      <PageHeader title="Coding tasks" description="The small codebases candidates work in during the coding stages. Try one yourself: you get the same workspace, tickets and tests a candidate gets, with your own timer." />
      {error && <div className="mb-4"><Notice tone="error">{error}</Notice></div>}
      {data.runner === 'none' && <div className="mb-4"><Notice tone="warning">Coding workspaces need Vercel Sandbox on this server, so they can't be opened here yet.</Notice></div>}
      {data.runner === 'local' && user?.role === 'admin' && <div className="mb-4"><Notice tone="info">This server runs workspaces in local folders (development mode). In production they run in Vercel Sandbox.</Notice></div>}
      <div className="mb-5 flex flex-wrap items-center gap-3 text-[13px] text-slate-600">
        <label htmlFor="practice-ai" className="font-medium text-slate-700">AI assistant when you try a task</label>
        <select id="practice-ai" className="input w-auto h-9" value={aiPolicy} onChange={e => setAiPolicy(e.target.value)}>
          <option value="pair">Pair: explains and suggests changes</option>
          <option value="explain">Explain: never writes code</option>
          <option value="off">Off</option>
        </select>
        <span className="text-[12px] text-slate-500">As a recruiter can set it when scheduling. A run you've already started keeps its mode until it ends; trying the other part starts a fresh run.</span>
      </div>
      <div className="grid gap-6 xl:grid-cols-2">
        {data.tasks.map(t => {
          const features = (t.features || []).filter(f => f.validated);
          return (
          <Card key={t.id} title={t.title} description={t.summary}
            actions={<div className="flex flex-wrap gap-2">
              <button type="button" className="btn btn-primary btn-sm" disabled={!!opening || data.runner === 'none'} onClick={() => tryTask(t.id)}>
                {opening === `${t.id}:fix` ? <Spinner size={14} className="text-white" /> : <Play size={13} />} Try the tickets</button>
              {features.length > 0 && (
                <button type="button" className="btn btn-secondary btn-sm" disabled={!!opening || data.runner === 'none'} onClick={() => tryTask(t.id, 'build')}>
                  {opening === `${t.id}:build` ? <Spinner size={14} /> : <Hammer size={13} />} Try the feature</button>
              )}
            </div>}>
            <div className="flex flex-wrap items-center gap-2 text-[12px] text-slate-600">
              <Pill tone="slate"><Code2 size={11} className="inline -mt-0.5 mr-1" />{t.stack_label || `${t.stack.language} · ${t.stack.framework}`}</Pill>
              <span className="inline-flex items-center gap-1"><ShieldCheck size={13} className="text-emerald-600" /> {t.bugs.filter(b => b.validated).length} of {t.bugs.length} bugs validated</span>
              <span className="font-mono text-slate-400">v{t.version} · {t.fingerprint}</span>
            </div>
            {t.ladders?.validated > 1 && (
              <p className="mt-3 flex items-start gap-2 text-[12.5px] text-slate-600"><Shuffle size={13} className="mt-0.5 shrink-0 text-brand-600" />
                <span>Each interview gets one of {t.ladders.usable} proved sets of {t.slots.length} tickets, so a leaked answer doesn't help the next candidate.
                  {t.calibrated_at ? ` Solve rates from ${t.calibration_interviews} graded interview${t.calibration_interviews === 1 ? '' : 's'}.` : ' Difficulties are first estimates until graded interviews give solve rates.'}</span></p>
            )}
            <Tickets t={t} />
            {features.length > 0 && (
              <ol className="mt-4 space-y-2">
                {features.map(f => (
                  <li key={f.id} className="flex items-start gap-3 text-[13px]">
                    <span className="font-mono text-[11px] text-slate-400 pt-0.5">F</span>
                    <span className="flex-1 text-slate-800">{f.title}<span className="block text-[11.5px] text-slate-500">Feature ticket · {f.mutants} seeded bugs measure the strength of the tests written for it</span></span>
                  </li>
                ))}
              </ol>
            )}
            <p className="mt-4 text-[12px] text-slate-500">Tickets open one at a time, each with its own time box. Candidates see only the ticket text; the hidden tests that check each fix never leave the server.{t.ladders?.validated > 1 ? ' Trying the tickets draws a set at random.' : ''}{features.length > 0 ? ' The feature comes after the tickets: a short plan first, then the code and a test.' : ''}</p>
          </Card>
          );
        })}
      </div>
    </>
  );
}
