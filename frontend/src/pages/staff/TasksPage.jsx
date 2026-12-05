import React, { useEffect, useState } from 'react';
import { Play, ShieldCheck, Code2, Hammer } from 'lucide-react';
import { api } from '../../lib/api';
import { navigate } from '../../lib/router';
import { useAuth } from '../../lib/auth';
import { PageHeader, Card, Loading, Notice, Pill, Spinner } from '../../components/ui';

/* The coding tasks candidates work in during the Fix and Build stages, and a way to try one exactly as a
   candidate would (same workspace, tickets and tests): the bug tickets, or the feature on its own.
   Root causes are never shown here. */

function Difficulty({ level }) {
  return <span className="inline-flex gap-0.5" title={`Difficulty ${level} of 3`}>{[1, 2, 3].map(i => <span key={i} className={`w-1.5 h-1.5 rounded-full ${i <= level ? 'bg-brand-500' : 'bg-slate-200'}`} />)}</span>;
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
      <div className="grid gap-6 lg:grid-cols-2">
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
              <Pill tone="slate"><Code2 size={11} className="inline -mt-0.5 mr-1" />{t.stack.language} · {t.stack.framework}</Pill>
              <span className="inline-flex items-center gap-1"><ShieldCheck size={13} className="text-emerald-600" /> {t.bugs.filter(b => b.validated).length} of {t.bugs.length} bugs validated</span>
              <span className="font-mono text-slate-400">v{t.version} · {t.fingerprint}</span>
            </div>
            <ol className="mt-4 space-y-2">
              {t.tickets.map((title, i) => (
                <li key={i} className="flex items-start gap-3 text-[13px]">
                  <span className="font-mono text-[11px] text-slate-400 pt-0.5">T{i + 1}</span>
                  <span className="flex-1 text-slate-800">{title}</span>
                  <Difficulty level={t.bugs[i]?.difficulty || 1} />
                </li>
              ))}
              {features.map(f => (
                <li key={f.id} className="flex items-start gap-3 text-[13px]">
                  <span className="font-mono text-[11px] text-slate-400 pt-0.5">F</span>
                  <span className="flex-1 text-slate-800">{f.title}<span className="block text-[11.5px] text-slate-500">Feature ticket · {f.mutants} seeded bugs measure the strength of the tests written for it</span></span>
                </li>
              ))}
            </ol>
            <p className="mt-4 text-[12px] text-slate-500">Tickets open one at a time, each with its own time box. Candidates see only the ticket text; the hidden tests that check each fix never leave the server.{features.length > 0 ? ' The feature comes after the tickets: a short plan first, then the code and a test.' : ''}</p>
          </Card>
          );
        })}
      </div>
    </>
  );
}
