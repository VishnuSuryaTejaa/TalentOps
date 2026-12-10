import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowLeft, Sparkles, Send, ThumbsUp, ArrowRightCircle, PauseCircle, ThumbsDown, MessageSquare, FlaskConical, Radio, ChevronDown, AlertTriangle } from 'lucide-react';
import { api } from '../../lib/api';
import { Link } from '../../lib/router';
import { Card, Loading, Notice, Spinner, EmptyState, ScoreBar, DecisionBadge, RecommendationBadge, StatusBadge, formatDateTime, relativeTime } from '../../components/ui';
import EvaluationV2 from '../../components/EvaluationV2';
import CodingExercise from '../../components/CodingExercise';
import StageStrip from '../../components/report/StageStrip';
import DefendStage from '../../components/report/DefendStage';
import { AnswerRow } from '../../components/report/Evidence';
import IntegrityPanel from '../../components/report/IntegrityPanel';
import SetupSummary from '../../components/report/SetupSummary';
import { integrityReport } from '../../components/workspace/clients';

const num = (v) => { const n = Number(v); return Number.isFinite(n) ? n : null; };
const pct01 = (v) => { const n = num(v); return n == null ? null : Math.round(n <= 1 ? n * 100 : n); };
const titleCase = (s = '') => s.replace(/[_-]+/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
const toIntegrity = () => document.getElementById('integrity')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
// The graded feature (Build), for the stage strip.
const FEATURE_OUTCOME = { accepted: 'Feature accepted', partly: 'Feature partly built', not_built: 'Feature not built', unknown: 'The feature couldn’t be tested' };

const DECISIONS = [
  { id: 'advance', label: 'Advance', hint: 'Move to the next round', icon: ArrowRightCircle, cls: 'peer-checked:border-brand-500 peer-checked:bg-brand-50' },
  { id: 'hire', label: 'Hire', hint: 'Make an offer', icon: ThumbsUp, cls: 'peer-checked:border-emerald-500 peer-checked:bg-emerald-50' },
  { id: 'hold', label: 'Hold', hint: 'Decide later', icon: PauseCircle, cls: 'peer-checked:border-amber-500 peer-checked:bg-amber-50' },
  { id: 'reject', label: 'Reject', hint: 'Not moving forward', icon: ThumbsDown, cls: 'peer-checked:border-rose-500 peer-checked:bg-rose-50' },
];

const TALK_PREVIEW = 3;      // answers shown before "Show all"

/** The page's sections, in a bar that stays under the app bar. `items`: [element id, label, count?]. */
function SectionNav({ items }) {
  const jump = (id) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  return (
    <nav aria-label="On this page" className="sticky top-14 z-10 -mx-2 mb-4 px-2 py-2 flex gap-1 overflow-x-auto bg-paper/90 backdrop-blur-md">
      {items.map(([id, label, count]) => (
        <button key={id} type="button" onClick={() => jump(id)}
          className="inline-flex items-center gap-1.5 h-8 px-2.5 rounded-md text-ui font-medium text-slate-600 whitespace-nowrap hover:text-slate-950 hover:bg-slate-900/[0.05]">
          {label}{count != null && <span className="count">{count}</span>}
        </button>
      ))}
    </nav>
  );
}

/** Integrity flags still waiting for a person (app/rooms/integrity.py): they never change the rating. */
function IntegrityPending({ summary }) {
  if (!summary?.open) return null;
  return (
    <Notice tone="warning">
      <button type="button" onClick={toIntegrity} className="text-left hover:underline underline-offset-2">
        {summary.open} integrity flag{summary.open === 1 ? '' : 's'} still to decide on.
      </button>
    </Notice>
  );
}

function DecisionPanel({ interview, onSaved, integrity = null }) {
  const existing = interview.decision;
  const [editing, setEditing] = useState(!existing);
  const [decision, setDecision] = useState(existing?.decision || '');
  const [notes, setNotes] = useState(existing?.notes || '');
  const [notify, setNotify] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  const save = async () => {
    if (!decision) return setError('Choose a decision.');
    setBusy(true); setError('');
    try {
      const d = await api(`/api/interviews/${interview.room_id}/decision`, { method: 'POST', body: { decision, notes, notify_candidate: notify } });
      const emailed = d.email?.status;
      setMessage(emailed === 'sent' ? 'Decision saved and the candidate was emailed.'
        : emailed === 'not_configured' ? "Decision saved. Email isn't set up, so the candidate wasn't notified — the recruiter will follow up."
        : 'Decision saved. The recruiter can see it on their dashboard.');
      setEditing(false);
      onSaved?.(d.decision);
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  };

  if (!editing && existing) {
    return (
      <Card title="Your decision" actions={<button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditing(true)}>Change</button>}>
        <div className="space-y-3">
          {message && <Notice tone="success">{message}</Notice>}
          <DecisionBadge decision={existing.decision} />
          {existing.notes && <p className="text-body text-slate-700 whitespace-pre-wrap">{existing.notes}</p>}
          <p className="text-caption text-slate-600">By {existing.decided_by_name} · {relativeTime(existing.decided_at)}
            {existing.candidate_notified === 'sent' && ' · candidate emailed'}</p>
        </div>
      </Card>
    );
  }

  return (
    <Card id="review-decision" title="Record your decision" description="Recruiters see your decision and notes.">
      <div className="space-y-4">
        {error && <Notice tone="error">{error}</Notice>}
        <IntegrityPending summary={integrity} />
        <fieldset>
          <legend className="sr-only">Decision</legend>
          <div className="grid grid-cols-2 gap-2">
            {DECISIONS.map(({ id, label, hint, icon: Icon, cls }) => (
              <label key={id} className="cursor-pointer">
                <input type="radio" name="decision" value={id} checked={decision === id} onChange={() => setDecision(id)} className="peer sr-only" />
                <span className={`flex flex-col gap-0.5 rounded-lg border border-slate-200 p-3 hover:border-slate-300 peer-focus-visible:ring-2 peer-focus-visible:ring-brand-500 ${cls}`}>
                  <span className="flex items-center gap-1.5 text-body font-medium text-slate-900"><Icon size={15} /> {label}</span>
                  <span className="text-caption text-slate-600">{hint}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
        <div>
          <label htmlFor="d-notes" className="label">Notes <span className="font-normal text-slate-500">(why, and anything for the recruiter)</span></label>
          <textarea id="d-notes" rows={3} className="input" value={notes} onChange={e => setNotes(e.target.value)} />
        </div>
        {decision && decision !== 'hold' && (
          <label className="flex items-start gap-2 text-body text-slate-700">
            <input type="checkbox" className="w-4 h-4 mt-0.5 accent-brand-600" checked={notify} onChange={e => setNotify(e.target.checked)} />
            <span>Email the candidate now <span className="block text-caption text-slate-600">Otherwise the recruiter follows up personally.</span></span>
          </label>
        )}
        <div className="flex gap-2">
          <button type="button" className="btn btn-primary flex-1" onClick={save} disabled={busy}>{busy && <Spinner size={16} className="text-white" />} Save decision</button>
          {existing && <button type="button" className="btn btn-secondary" onClick={() => setEditing(false)}>Cancel</button>}
        </div>
      </div>
    </Card>
  );
}

function DebriefChat({ roomId }) {
  const [messages, setMessages] = useState([]);
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const endRef = useRef(null);
  useEffect(() => { endRef.current?.scrollIntoView({ block: 'nearest' }); }, [messages]);

  const ask = async (q) => {
    const text = (q ?? question).trim();
    if (!text || busy) return;
    setQuestion('');
    setMessages(m => [...m, { role: 'you', text }]);
    setBusy(true);
    try {
      const d = await api('/api/debrief/turn', { method: 'POST', body: { interview_id: roomId, hr_question: text } });
      setMessages(m => [...m, { role: 'ai', text: d.response_text || 'No answer.' }]);
    } catch (e) {
      setMessages(m => [...m, { role: 'ai', text: `Sorry — ${e.message}`, error: true }]);
    } finally { setBusy(false); }
  };

  const suggestions = ['What are the main strengths?', 'What are the biggest risks?', 'What should the next round probe?'];
  return (
    <Card title="Ask about this interview" description="AI debrief grounded in the transcript and scorecard">
      <div className="space-y-3">
        {messages.length === 0 && (
          <div className="flex flex-wrap gap-2">
            {suggestions.map(s => <button key={s} type="button" className="btn btn-secondary btn-sm" onClick={() => ask(s)}>{s}</button>)}
          </div>
        )}
        {messages.length > 0 && (
          <div className="space-y-3 max-h-80 overflow-y-auto pr-1">
            {messages.map((m, i) => (
              <div key={i} className={`text-body rounded-lg px-3 py-2 ${m.role === 'you' ? 'bg-brand-50 text-brand-900 ml-6' : m.error ? 'bg-rose-50 text-rose-800 mr-6' : 'bg-slate-50 text-slate-800 mr-6'}`}>
                {m.role === 'ai' && <Sparkles size={13} className="inline mr-1 -mt-0.5 text-brand-500" />}{m.text}
              </div>
            ))}
            {busy && <div className="flex items-center gap-2 text-caption text-slate-600"><Spinner size={14} /> Thinking…</div>}
            <div ref={endRef} />
          </div>
        )}
        <form onSubmit={e => { e.preventDefault(); ask(); }} className="flex gap-2">
          <input className="input" placeholder="Ask a question…" value={question} onChange={e => setQuestion(e.target.value)} aria-label="Question about this interview" />
          <button type="submit" className="btn btn-primary" disabled={busy || !question.trim()} aria-label="Ask"><Send size={16} /></button>
        </form>
      </div>
    </Card>
  );
}

export default function ReviewPage({ roomId }) {
  const [interview, setInterview] = useState(null);
  const [evaluation, setEvaluation] = useState(null);
  const [evalState, setEvalState] = useState('loading'); // loading | live | pending | ready | missing
  const [error, setError] = useState('');
  const [coding, setCoding] = useState(undefined);       // the coding stage's summary (null: no coding stage)
  const [mark, setMark] = useState(null);                // the answer a claim's link opened: {turn, start, end}
  const [integrity, setIntegrity] = useState(null);      // the integrity flags and reviewers' decisions
  const evaluated = evalState === 'ready';
  const [reliability, setReliability] = useState(null);  // model calls: time, tokens, estimated cost, degradations
  const [allAnswers, setAllAnswers] = useState({ talk: false, defend: false });   // "Show all" in the two answer lists
  // A claim's link: its answer may be in the part of a list that is folded, so both lists open first.
  const showAnswer = useCallback((m) => { setAllAnswers({ talk: true, defend: true }); setMark({ ...m, at: Date.now() }); }, []);

  // The coding stage: what happened, how they worked and the interview's stages. Loaded again once the
  // evaluation arrives, when the final code has been graded.
  useEffect(() => {
    let alive = true;
    api(`/api/rooms/${roomId}/replay?summary=true`).then(d => alive && setCoding(d)).catch(() => alive && setCoding(null));
    return () => { alive = false; };
  }, [roomId, evaluated]);

  // How the models behaved during this interview; loaded again once the evaluation's own calls are in.
  useEffect(() => {
    let alive = true;
    api(`/api/rooms/${roomId}/reliability`).then(d => alive && setReliability(d)).catch(() => alive && setReliability(null));
    return () => { alive = false; };
  }, [roomId, evaluated]);

  useEffect(() => {
    if (mark) document.getElementById(`answer-${mark.turn}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [mark]);

  // The integrity flags; loaded again once the evaluation arrives (the explanation gap needs it).
  useEffect(() => {
    let alive = true;
    integrityReport(roomId).then(d => alive && setIntegrity(d)).catch(() => alive && setIntegrity(null));
    return () => { alive = false; };
  }, [roomId, evaluated]);

  const loadInterview = useCallback(async () => {
    try {
      const d = await api('/api/interviews/scheduled');
      const iv = d.interviews.find(i => i.room_id === roomId);
      if (!iv) setError('This interview could not be found.'); else setInterview(iv);
    } catch (e) { setError(e.message); }
  }, [roomId]);

  useEffect(() => { loadInterview(); }, [loadInterview]);

  useEffect(() => {
    let cancelled = false;
    let timer;
    const fetchEval = async (attempt = 0) => {
      try {
        const d = await api(`/api/interviews/${roomId}/evaluation`);
        if (!cancelled) { setEvaluation(d); setEvalState('ready'); }
      } catch (e) {
        if (cancelled) return;
        // Still running: it's evaluated when it ends, so keep checking at a slower pace for as long as that takes.
        if (e.status === 409) { setEvalState('live'); timer = setTimeout(() => fetchEval(0), 15000); }
        else if (e.status === 404 && attempt < 40) { setEvalState('pending'); timer = setTimeout(() => fetchEval(attempt + 1), 5000); }
        else setEvalState('missing');
      }
    };
    fetchEval();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [roomId]);

  if (error) return <div className="space-y-4"><BackLink /><Notice tone="error">{error}</Notice></div>;
  if (!interview) return <Loading />;

  const rec = evaluation?.final_recommendation || {};
  const overall = num(rec.overall_suitability_score);
  const competencies = evaluation?.detailed_competencies?.length ? evaluation.detailed_competencies : (evaluation?.scorecard?.competencies || []);
  const behavior = evaluation?.behavioral_metrics || {};
  const qa = (evaluation?.full_transcript_evaluations || []).filter(t => t.question || t.candidate_answer);
  const isV2 = rec.evaluator_version === 'v2';
  const defendPlan = isV2 && coding && evaluation?.scorecard?.v2?.defend?.probes?.length ? evaluation.scorecard.v2.defend : null;
  const staged = Boolean(coding?.stages?.length);
  // The Read answers have their own card ("Reading the code", in the evaluation), rated by the Read judges.
  const readPlan = isV2 && evaluation?.scorecard?.v2?.read?.questions?.length ? evaluation.scorecard.v2.read : null;
  const talkRows = qa.filter(t => !(defendPlan && t.stage === 'defend') && !(readPlan && t.stage === 'read'));
  const defendRows = defendPlan ? qa.filter(t => t.stage === 'defend') : [];
  const qLabel = (t, i) => (t.kind === 'follow_up' ? 'Follow-up:' : t.stage === 'defend' && t.probe ? `${t.probe}.` : t.stage === 'read' && t.read_q ? `${t.read_q}.`
    : isV2 && t.kit_q ? `Q${t.kit_q}.` : `Q${t.question_number || i + 1}.`);
  const notes = (t) => t.evaluator_notes ? (
    <p className="text-caption text-slate-600"><span className="font-medium text-slate-600">Evaluator:</span> {t.evaluator_notes}
      {num(t.technical_accuracy) != null && <span className="ml-1 tabular-nums">({Math.round(num(t.technical_accuracy))}/100)</span>}</p>
  ) : null;

  // What each stage showed, for the stage strip.
  const g = coding?.grading;
  const fixed = g?.status === 'graded' ? g.tickets.filter(t => t.state === 'fixed').length : coding?.tickets?.filter(t => t.status === 'done').length;
  const reached = (coding?.tickets || []).filter(t => !['locked', 'not_reached'].includes(t.status)).length;
  const runs = coding?.behavior?.testing?.runs;
  const feature = g?.status === 'graded' ? g.feature : null;
  const outcomes = {
    ...(evaluated && talkRows.length ? { talk: `${talkRows.length} answer${talkRows.length === 1 ? '' : 's'}${isV2 ? ' · rated by the kit’s judges' : ''}` } : {}),
    ...(readPlan ? { read: `${readPlan.questions.length} question${readPlan.questions.length === 1 ? '' : 's'} about the code · ${readPlan.questions.filter(q => q.turns?.length).length} answered` } : {}),
    ...(coding ? { fix: `${fixed ?? 0} of ${reached || coding.tickets.length} ticket${(reached || coding.tickets.length) === 1 ? '' : 's'} fixed${g?.status === 'graded' ? ' in the final code' : ''}${runs != null ? ` · ${runs ? `ran the tests ${runs === 1 ? 'once' : runs === 2 ? 'twice' : `${runs} times`}` : 'never ran the tests'}` : ''}` } : {}),
    ...(feature ? { build: `${FEATURE_OUTCOME[feature.state] || 'The feature'}${feature.tests_passed != null ? ` · ${feature.tests_passed} of ${feature.tests_total} checks pass` : ''}${feature.plans ? '' : ' · no plan'}` } : {}),
    ...(defendPlan ? { defend: `${defendPlan.probes.length} questions about their work · ${defendPlan.probes.filter(p => p.turns?.length).length} answered` } : {}),
  };
  const sections = [evaluated && talkRows.length && 'talk', readPlan && 'read', coding && 'fix', coding && 'build', defendPlan && 'defend'].filter(Boolean);
  const v2 = isV2 ? evaluation?.scorecard?.v2 || {} : {};
  const navItems = [
    evaluated && ['review-summary', 'Summary'],
    evaluated && isV2 && ['review-competencies', 'Competencies', competencies.length],
    evaluated && (v2.next_round?.length > 0 || v2.claims?.length > 0) && ['review-next', 'Next round'],
    readPlan && ['stage-read', 'Read'],
    evaluated && ['stage-talk', staged ? 'Talk' : 'Questions', talkRows.length],
    coding && ['stage-fix', 'Coding exercise'],
    defendPlan && ['stage-defend', 'Defend', defendPlan.probes.length],
    integrity && ['integrity', 'Integrity', integrity.summary?.open || undefined],
    ['review-decision', 'Decision'],
  ].filter(Boolean);

  return (
    <>
      <BackLink />
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3 mb-6">
        <div>
          <p className="eyebrow mb-3 flex items-center gap-2"><span className="w-1.5 h-1.5 bg-brand-500" />Interview review / {interview.role_title || "Role"}</p>
          <h1 className="display text-page sm:text-page-lg text-slate-950">{interview.candidate_name}</h1>
          <p className="text-body text-slate-600 mt-1">{interview.role_title} · interviewed {formatDateTime(interview.started_at || interview.slot_iso)} · {interview.questions_answered || 0} {interview.questions_answered === 1 ? 'answer' : 'answers'}{interview.answer_mode === 'typed' ? ' (typed)' : ''}{interview.accommodations?.labels?.length ? ` · ${interview.accommodations.labels.join(', ')}` : ''}{interview.ended_by ? ` · ended by ${interview.ended_by}` : ''}</p>
        </div>
        <div className="flex items-center gap-2"><StatusBadge status={interview.status} /><DecisionBadge decision={interview.decision?.decision} /></div>
      </div>

      {evaluated && <SectionNav items={navItems} />}

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6 items-start">
        <div className="xl:col-span-2 space-y-6">
          {staged && <StageStrip stages={coding.stages} outcomes={outcomes} sections={sections} />}
          {evalState === 'loading' && <Card><Loading label="Loading the evaluation…" /></Card>}
          {evalState === 'live' && <Card><EmptyState icon={Radio} title="The interview is still running" description="It's evaluated when it ends. This page updates by itself." /></Card>}
          {evalState === 'pending' && <Card><Loading label="The AI evaluation is still being generated — this page updates automatically." /></Card>}
          {evalState === 'missing' && <Card><EmptyState title="No evaluation available" description="This interview had no recorded answers to evaluate." /></Card>}

          {evaluated && (isV2 ? (
            <EvaluationV2 evaluation={evaluation} roomId={roomId} onShowAnswer={showAnswer} worked={coding?.behavior || null} showDefend={!defendPlan}
              integrity={integrity?.summary || null} onShowIntegrity={toIntegrity} />
          ) : (
            <>
              <Card id="review-summary">
                <div className="flex flex-col sm:flex-row gap-6">
                  <div className="sm:w-40 shrink-0 text-center sm:text-left">
                    <p className="text-caption font-medium text-slate-600">Overall fit</p>
                    <p className="stat text-display-m text-slate-950 mt-2">{overall != null ? Math.round(overall) : '—'}<span className="text-title font-normal text-slate-500">/100</span></p>
                    <div className="mt-2"><ScoreBar value={overall || 0} /></div>
                    <div className="mt-3"><RecommendationBadge value={rec.hiring_recommendation} /></div>
                  </div>
                  <div className="min-w-0">
                    <p className="flex items-center gap-1.5 text-body font-semibold text-slate-900"><Sparkles size={15} className="text-brand-500" /> AI summary</p>
                    <p className="text-body text-slate-700 leading-relaxed mt-1.5">{rec.executive_summary || 'No summary was produced.'}</p>
                    {evaluation.scorecard?.needs_human_review && String(evaluation.scorecard.needs_human_review) !== 'false' && (
                      <div className="mt-3"><Notice tone="warning">The AI flagged this interview for careful human review — weigh the transcript over the score.</Notice></div>
                    )}
                  </div>
                </div>
              </Card>

              {competencies.length > 0 && (
                <Card title="Competencies" bodyClassName="divide-y divide-slate-100">
                  {competencies.map((c, i) => {
                    const score = pct01(c.technical_accuracy ?? c.score);
                    return (
                      <div key={i} className="px-5 py-4">
                        <div className="flex items-center justify-between gap-4 mb-2">
                          <p className="text-body font-medium text-slate-900">{titleCase(c.competency_id || `Competency ${i + 1}`)}</p>
                          <span className="text-body font-semibold tabular-nums text-slate-700">{score ?? '—'}{score != null && <span className="font-normal text-slate-500">/100</span>}</span>
                        </div>
                        <ScoreBar value={score || 0} />
                        <div className="grid sm:grid-cols-2 gap-3 mt-3 text-body">
                          {c.strengths?.length > 0 && <div><p className="text-caption font-medium text-emerald-700 mb-1">Strengths</p><ul className="list-disc pl-4 space-y-1 text-slate-600">{c.strengths.slice(0, 3).map((s, j) => <li key={j}>{s}</li>)}</ul></div>}
                          {c.areas_for_improvement?.length > 0 && <div><p className="text-caption font-medium text-amber-700 mb-1">Gaps</p><ul className="list-disc pl-4 space-y-1 text-slate-600">{c.areas_for_improvement.slice(0, 3).map((s, j) => <li key={j}>{s}</li>)}</ul></div>}
                        </div>
                      </div>
                    );
                  })}
                </Card>
              )}
            </>
          ))}

          {evaluated && (
            <Card id="stage-talk" title={<>{staged ? 'Talk · questions and answers' : 'Questions and answers'}{talkRows.length > 0 && <span className="count ml-2 align-middle">{talkRows.length}</span>}</>}
              description={staged ? 'The kit’s questions and the candidate’s answers, with the evaluator’s notes' : 'What the candidate said, with the evaluator’s notes'}
              bodyClassName="divide-y divide-slate-100">
              {talkRows.length === 0 ? <EmptyState icon={MessageSquare} title="No transcript" /> : (allAnswers.talk ? talkRows : talkRows.slice(0, TALK_PREVIEW)).map((t, i) => (
                <React.Fragment key={t.question_number || i}>
                  {t.stage === 'defend' && talkRows[i - 1]?.stage !== 'defend' && (
                    <p className="px-5 py-2.5 bg-slate-50/80 flex items-center gap-1.5 text-caption text-slate-600">
                      <FlaskConical size={12} className="text-brand-500" /> About their own work on the coding exercise (Defend) · rated against the record of that work
                    </p>
                  )}
                  {isV2 ? <AnswerRow row={t} label={qLabel(t, i)} mark={mark}>{notes(t)}</AnswerRow> : (
                    <div className="px-5 py-4 space-y-2">
                      <p className="text-body font-medium text-slate-900"><span className="text-slate-500 mr-1">{qLabel(t, i)}</span>{t.question}</p>
                      <p className="text-body text-slate-700 bg-slate-50 rounded-lg px-3 py-2 border border-slate-100">{t.candidate_answer || <span className="italic text-slate-500">No answer</span>}</p>
                      {notes(t)}
                    </div>
                  )}
                </React.Fragment>
              ))}
              {talkRows.length > TALK_PREVIEW && (
                <button type="button" onClick={() => setAllAnswers(a => ({ ...a, talk: !a.talk }))} aria-expanded={allAnswers.talk}
                  className="w-full px-5 py-3 flex items-center justify-center gap-1.5 text-ui font-medium text-slate-700 hover:bg-slate-50">
                  <ChevronDown size={15} className={`transition-transform ${allAnswers.talk ? 'rotate-180' : ''}`} aria-hidden="true" />
                  {allAnswers.talk ? 'Show fewer' : `Show all ${talkRows.length} answers`}
                </button>
              )}
            </Card>
          )}

          <CodingExercise id="stage-fix" roomId={roomId} summary={coding}
            aiJudgment={(evaluation?.detailed_competencies || []).find(c => c.competency_id === 'task.ai_judgment')} />

          {defendPlan && (
            <Card id="stage-defend" title={<>Defend · questions about their work <span className="count ml-2 align-middle">{defendPlan.probes.length}</span></>} bodyClassName="p-0"
              description="Planned from the record of the candidate’s own coding work. Each rests on the facts shown, linked to their moments in the replay. Separate judges rated the answers against that record; the kit’s judges rated only the kit questions.">
              <DefendStage plan={defendPlan} answers={defendRows} mark={mark} replayBase={`/manager/review/${roomId}/replay`}
                t0={coding?.behavior?.began_ms ?? null} notes={notes}
                expanded={allAnswers.defend} onToggle={() => setAllAnswers(a => ({ ...a, defend: !a.defend }))} />
            </Card>
          )}

          <IntegrityPanel roomId={roomId} report={integrity} onChange={setIntegrity} onShowAnswer={showAnswer} />
        </div>

        <div className="space-y-6 xl:sticky xl:top-28 xl:max-h-[calc(100vh-11rem)] xl:overflow-y-auto">
          <DecisionPanel interview={interview} integrity={integrity?.summary || null} onSaved={(decision) => setInterview(iv => ({ ...iv, decision }))} />
          <CandidateReportsCard roomId={roomId} onShowAnswer={showAnswer} />
          <SetupSummary interview={interview} />
          {Object.keys(behavior).length > 0 && (
            <Card title="Communication">
              <div className="space-y-3">
                {Object.entries(behavior).map(([k, v]) => (
                  <div key={k}>
                    <div className="flex justify-between text-body mb-1"><span className="text-slate-600">{titleCase(k)}</span><span className="tabular-nums font-medium">{pct01(v) ?? '—'}{pct01(v) != null && <span className="font-normal text-slate-500">/100</span>}</span></div>
                    <ScoreBar value={pct01(v) || 0} />
                  </div>
                ))}
              </div>
            </Card>
          )}
          <ReliabilityCard data={reliability} />
          {evalState === 'ready' && <DebriefChat roomId={roomId} />}
        </div>
      </div>
    </>
  );
}

const seconds = (ms) => `${(ms / 1000).toFixed(1)} s`;

/** How the models behaved in this interview: anything degraded first, then time, tokens and estimated cost. */
function ReliabilityCard({ data }) {
  if (!data || !data.calls) return null;
  const rows = [
    ['Model calls', `${data.calls}${data.failed ? ` · ${data.failed} failed` : ''}`],
    data.latency_ms && ['Typical wait', `${seconds(data.latency_ms.median)} · longest ${seconds(data.latency_ms.max)}`],
    ['Tokens', data.tokens.total.toLocaleString()],
    ['Estimated cost', `${data.cost_is_rough ? 'about ' : ''}$${data.cost_usd.toFixed(3)}`],
  ].filter(Boolean);
  return (
    <Card title="Reliability" description="How the AI models behaved during this interview.">
      {data.degradations.length > 0 ? (
        <ul className="mb-3 space-y-2">
          {data.degradations.map(d => (
            <li key={d.kind} className="rounded-md bg-signal-100/60 px-3 py-2 text-caption text-slate-700">{d.text}</li>
          ))}
        </ul>
      ) : <p className="mb-3 text-caption text-slate-600">Nothing was degraded: every model call was answered by its usual model.</p>}
      <dl className="space-y-1.5">
        {rows.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-3 text-body">
            <dt className="text-slate-600">{k}</dt><dd className="tabular-nums font-medium text-right">{v}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 text-caption text-slate-500">The cost is an estimate at list prices; the free tier is not charged.</p>
    </Card>
  );
}

/* Problems the candidate reported during the interview (app/api/routes/messages.py) and the team's answers.
   Context for reading the answers: never part of the AI's assessment. Adjustment requests are not shown. */
function CandidateReportsCard({ roomId, onShowAnswer }) {
  const [items, setItems] = useState([]);
  useEffect(() => {
    let alive = true;
    api(`/api/rooms/${roomId}/reports`).then(d => alive && setItems(d.items || [])).catch(() => alive && setItems([]));
    return () => { alive = false; };
  }, [roomId]);
  const reports = items.filter(i => i.by === 'sender');
  if (!reports.length) return null;
  const where = (r) => r?.phase === 'lobby' ? 'Before the interview' : r?.phase === 'ended' ? 'After the interview'
    : [r?.turn ? `Turn ${r.turn}` : 'During the interview', r?.stage_label].filter(Boolean).join(' · ');
  return (
    <Card title={<>Reported by the candidate <span className="count ml-2 align-middle">{reports.length}</span></>}
      description="Problems they told us about. Keep them in mind when you read the answers; they are not part of the AI’s assessment.">
      <ol className="space-y-4">
        {items.map(i => i.by === 'sender' ? (
          <li key={i.id}>
            <p className="flex items-center gap-1.5 text-body font-medium text-slate-900"><AlertTriangle size={14} className="shrink-0 text-rose-600" />{i.label}</p>
            {i.text && <p className="mt-1 text-body text-slate-700 whitespace-pre-wrap break-words">{i.text}</p>}
            <p className="mt-1 flex flex-wrap items-center gap-x-2 text-caption text-slate-600">
              <span>{where(i.report)} · {formatDateTime(i.at, { weekday: undefined, month: undefined, day: undefined })}</span>
              {i.report?.phase === 'live' && i.report?.turn && <button type="button" className="link font-medium text-slate-800" onClick={() => onShowAnswer({ turn: i.report.turn })}>Show the answer</button>}
            </p>
          </li>
        ) : (
          <li key={i.id} className="pl-3 border-l-2 border-slate-900/10">
            <p className="text-caption text-slate-600">Reply from {i.name} · {formatDateTime(i.at, { weekday: undefined, month: undefined, day: undefined })}</p>
            <p className="mt-0.5 text-body text-slate-700 whitespace-pre-wrap break-words">{i.text}</p>
          </li>
        ))}
      </ol>
    </Card>
  );
}

function BackLink() {
  return <Link to="/manager/interviews" className="inline-flex items-center gap-1.5 text-body text-slate-600 hover:text-slate-900 mb-4"><ArrowLeft size={16} /> All interviews</Link>;
}
