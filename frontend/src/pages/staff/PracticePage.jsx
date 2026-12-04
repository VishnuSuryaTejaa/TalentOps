import React, { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, Loader2, Play } from 'lucide-react';
import { api } from '../../lib/api';
import { navigate } from '../../lib/router';
import { useAuth } from '../../lib/auth';
import { BrandMark } from '../../components/visuals';
import WorkspaceView from '../../components/workspace/WorkspaceView';
import { practiceClient } from '../../components/workspace/clients';
import GradingSummary, { MeasuredRatings } from '../../components/workspace/GradingSummary';
import DefendQuestions from '../../components/workspace/DefendQuestions';

/* The questions an interview's Defend stage would ask about this run (planned once, then reused). */
function PracticeDefend({ pid }) {
  const [plan, setPlan] = useState(undefined);
  useEffect(() => {
    let alive = true;
    api(`/api/practice/${pid}/defend`, { method: 'POST' })
      .then(r => alive && setPlan(r)).catch(e => alive && setPlan({ error: e.message || 'Planning the questions failed.', failed: true }));
    return () => { alive = false; };
  }, [pid]);
  return (
    <div className="sm:col-span-2 border-t border-white/[0.08] pt-5 text-left">
      <p className="mb-2 font-mono text-[10px] uppercase tracking-[0.14em] text-cream/40">What the interviewer would ask about this work</p>
      {plan === undefined
        ? <p className="inline-flex items-center gap-2 text-[13px] text-cream/60"><Loader2 size={14} className="animate-spin" /> Planning questions from the record of this run…</p>
        : plan.failed ? <p className="text-[13px] text-rose-300">{plan.error}</p> : <DefendQuestions plan={plan} dark replayBase={`/practice/${pid}/replay`} />}
    </div>
  );
}

/* What an interview's evaluation would measure from this run: the final code graded in a fresh
   sandbox with the hidden tests, and the Debugging and Testing ratings that follow. */
function PracticeResults({ pid }) {
  const [res, setRes] = useState(undefined);
  useEffect(() => {
    let alive = true;
    api(`/api/practice/${pid}/grade`, { method: 'POST' })
      .then(r => alive && setRes(r)).catch(e => alive && setRes({ error: e.message || 'Grading failed.' }));
    return () => { alive = false; };
  }, [pid]);
  if (res === undefined) {
    return <p className="inline-flex items-center gap-2 text-[13px] text-cream/60"><Loader2 size={14} className="animate-spin" /> Grading the final code in a fresh sandbox with the hidden tests…</p>;
  }
  if (res.error) return <p className="text-[13px] text-rose-300">{res.error}</p>;
  return (
    <div className="grid gap-6 sm:grid-cols-2 border-t border-white/[0.08] pt-5">
      <GradingSummary grading={res.grading} dark />
      <div>
        <p className="mb-2 text-left font-mono text-[10px] uppercase tracking-[0.14em] text-cream/40">What an interview would score</p>
        <MeasuredRatings ratings={res.ratings} dark />
      </div>
      <PracticeDefend pid={pid} />
    </div>
  );
}

/* A staff member's practice run of a coding task, full screen like the candidate's. */
export default function PracticePage({ pid }) {
  const { user } = useAuth();
  const client = useMemo(() => practiceClient(pid), [pid]);
  const [closing, setClosing] = useState(false);
  const back = user?.role === 'recruiter' ? '/recruiter/tasks' : '/manager/tasks';
  useEffect(() => { document.title = 'Practice · TalentOps'; }, []);

  const close = async () => {
    setClosing(true);
    try { await api(`/api/practice/${pid}`, { method: 'DELETE' }); } catch { /* already gone */ }
    navigate(back);
  };

  return (
    <div className="h-screen flex flex-col bg-ink text-cream">
      <header className="flex items-center gap-3 px-4 h-12 border-b border-white/[0.07] shrink-0">
        <BrandMark size={22} />
        <span className="font-display text-[14px] font-medium">TalentOps</span>
        <span className="hidden sm:inline font-mono text-[10px] uppercase tracking-[0.14em] text-cream/40">/ Practice run · what a candidate sees</span>
        <button type="button" onClick={close} disabled={closing}
          className="ml-auto h-8 px-3 inline-flex items-center gap-1.5 border border-white/15 hover:border-white/35 font-mono text-[10.5px] uppercase tracking-[0.12em] disabled:opacity-40">
          <ArrowLeft size={13} /> Close practice
        </button>
      </header>
      <WorkspaceView client={client} endedLabel="Practice finished." endedDetails={<PracticeResults pid={pid} />}
        endedActions={<button type="button" onClick={() => navigate(`/practice/${pid}/replay`)}
          className="h-9 px-4 inline-flex items-center gap-2 bg-brand-500 hover:bg-brand-400 text-white font-mono text-[11px] uppercase tracking-[0.12em]">
          <Play size={13} /> Watch the replay</button>} />
    </div>
  );
}
