import React, { useEffect, useState } from 'react';
import { Scale, ShieldCheck, Quote, ListChecks, Fingerprint, AlertTriangle, CheckCircle2, CircleSlash, Check, ArrowUp, ArrowDown, FlaskConical, ChevronDown } from 'lucide-react';
import { api } from '../lib/api';
import { Card, Pill, Notice, RecommendationBadge } from './ui';
import DefendQuestions from './workspace/DefendQuestions';
import { AnswerChip, ReplayLink } from './report/Evidence';
import { codingMoments, parseEvidence } from './report/links';

/* Evaluation v2: ratings on the kit's 1–4 scale from independent judges, every one backed by
   quotes checked against the transcript, with the overall rating and recommendation computed
   by documented rules (app/services/scoring.py). Nothing here is a model's free-form opinion.
   Every claim links to its evidence: an answer chip opens the answer in the transcript with the
   quoted words marked (`onShowAnswer`), and the coding task's ratings link to their moments in the
   replay (`worked`: how they worked, from the replay summary). */

const CONFIDENCE = {
  high: ['High confidence', 'emerald'],
  medium: ['Medium confidence', 'sky'],
  low: ['Low confidence', 'rose'],
  none: ['Insufficient evidence', 'slate'],
};

/* The coding task's competencies: measured by hidden tests on the final code and, where the Defend stage
   asked about them, blended with the judges' ratings of the candidate's answers about that work (or,
   for what no test measures, rated from those answers alone). */
const UNSURE = { medium: 'medium confidence', low: 'uncertain' };
const JUDGED = { defend: 'Defend answers', read: 'Read answers', 'read+defend': 'Read + Defend answers' };
function measured(c) {
  if (c.rating == null) return [c.basis === 'defend' ? 'No evidence in Defend' : c.basis === 'read' ? 'No evidence in Read' : 'Not measured', 'slate'];
  if (c.basis === 'tests+defend') return [`Tests + Defend${UNSURE[c.confidence] ? ` · ${UNSURE[c.confidence]}` : ''}`, c.confidence === 'high' ? 'emerald' : c.confidence === 'medium' ? 'sky' : 'amber'];
  if (JUDGED[c.basis]) return [`${JUDGED[c.basis]}${UNSURE[c.confidence] ? ` · ${UNSURE[c.confidence]}` : ''}`, (CONFIDENCE[c.confidence] || CONFIDENCE.none)[1]];
  return c.confidence === 'low' ? ['Measured · uncertain', 'amber'] : ['Measured by tests', 'emerald'];
}

const fmt = (r) => (r == null ? '—' : Number(r).toFixed(Number.isInteger(Number(r)) ? 0 : 1));

function RatingBar({ value }) {
  const n = value == null ? 0 : Number(value);
  const tone = n >= 3 ? 'bg-emerald-500' : n >= 2 ? 'bg-amber-500' : 'bg-rose-500';
  return (
    <div className="flex gap-1 h-2 w-28" role="meter" aria-valuemin={1} aria-valuemax={4} aria-valuenow={value ?? undefined}>
      {[1, 2, 3, 4].map(k => <span key={k} className={`flex-1 rounded-[1px] ${value != null && k <= Math.round(n) ? tone : 'bg-slate-900/[0.07]'}`} />)}
    </div>
  );
}

/** One chip per answer the ids point into, with all its quotes on hover; a chip opens the answer with
    the first quote marked. */
function EvidenceRefs({ ids, quotes, onShow }) {
  if (!ids?.length) return null;
  const byAnswer = new Map();
  ids.forEach(id => {
    const span = parseEvidence(id);
    if (!span) return;
    const seen = byAnswer.get(span.turn) || { span, quotes: [] };
    byAnswer.set(span.turn, { ...seen, quotes: [...seen.quotes, quotes[id]] });
  });
  return (
    <span className="inline-flex gap-1 ml-1.5 align-middle">
      {[...byAnswer.entries()].map(([turn, e]) => <AnswerChip key={turn} turn={turn} span={e.span} quotes={e.quotes} onShow={onShow} />)}
    </span>
  );
}

/** The moments in the replay behind a coding competency's rating. */
function ReplayMoments({ competencyId, worked, base }) {
  const items = codingMoments(competencyId, worked);
  if (!items.length || !base) return null;
  return (
    <p className="mt-1.5 flex flex-wrap items-center gap-1 text-caption text-slate-600">
      <span className="mr-0.5">In the replay:</span>
      {items.map((m, i) => <ReplayLink key={i} base={base} moment={m.moment} t0={worked.began_ms} label={m.label} />)}
    </p>
  );
}

const VERDICTS = [
  ['agree', 'Agree', Check, 'border-emerald-600 bg-emerald-50 text-emerald-800'],
  ['too_high', 'Too high', ArrowDown, 'border-amber-600 bg-amber-50 text-amber-800'],
  ['too_low', 'Too low', ArrowUp, 'border-amber-600 bg-amber-50 text-amber-800'],
];

/** "Do you agree with this rating?" Feeds the evaluator's live agreement on the admin page. */
function Verdict({ roomId, competency, value, onChange }) {
  const [busy, setBusy] = useState(false);
  const pick = async (verdict) => {
    setBusy(true);
    try {
      await api(`/api/interviews/${roomId}/feedback`, { method: 'POST', body: { competency_id: competency.competency_id, verdict, ai_rating: competency.rating } });
      onChange(verdict);
    } catch { /* the review still works without feedback */ } finally { setBusy(false); }
  };
  return (
    <div className="flex items-center gap-1.5 mt-2.5" role="group" aria-label={`Do you agree with the ${competency.name} rating?`}>
      <span className="text-caption text-slate-500 mr-0.5">Your view:</span>
      {VERDICTS.map(([id, label, Icon, on]) => (
        <button key={id} type="button" disabled={busy} onClick={() => pick(id)} aria-pressed={value === id}
          className={`inline-flex items-center gap-1 h-6 px-2 rounded-full border text-caption transition-colors ${value === id ? on : 'border-slate-200 text-slate-600 hover:border-slate-400 hover:text-slate-800'}`}>
          <Icon size={11} /> {label}
        </button>
      ))}
    </div>
  );
}

export default function EvaluationV2({ evaluation, roomId, onShowAnswer = null, worked = null, showDefend = true, integrity = null, onShowIntegrity = null }) {
  const [verdicts, setVerdicts] = useState({});
  useEffect(() => {
    if (!roomId) return;
    api(`/api/interviews/${roomId}/feedback`).then(d => setVerdicts(d.mine || {})).catch(() => {});
  }, [roomId]);
  const rec = evaluation.final_recommendation || {};
  const v2 = evaluation.scorecard?.v2 || {};
  const comps = evaluation.detailed_competencies || [];
  const quotes = Object.fromEntries(comps.flatMap(c => (c.evidence || []).map(e => [e.id, e.quote])));
  const judges = v2.judges || [];
  const okJudges = judges.filter(j => j.status === 'ok').length;
  const rated = comps.filter(c => c.rating != null).length;
  const review = v2.review_reasons || [];
  const share = v2.rules?.measured_share;
  const replayBase = roomId ? `/manager/review/${roomId}/replay` : null;
  // A row's judges, quotes and replay moments open on request. Rows that need a closer look start open:
  // no rating, low confidence, or a must-have under the bar.
  const bar = v2.rules?.must_have_bar;
  const needsLook = (c) => c.rating == null || c.confidence === 'low' || (c.must_have && bar != null && c.rating < bar);
  const [open, setOpen] = useState(() => new Set(comps.filter(needsLook).map(c => c.competency_id)));
  const allOpen = comps.length > 0 && comps.every(c => open.has(c.competency_id));
  const toggle = (id) => setOpen(s => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  return (
    <>
      <Card id="review-summary">
        <div className="flex flex-col sm:flex-row gap-6">
          <div className="sm:w-44 shrink-0">
            <p className="text-caption font-medium text-slate-600">Overall rating</p>
            <p className="stat text-display-m text-slate-950 mt-2">{fmt(rec.overall_rating)}<span className="text-title font-normal text-slate-500">/4</span></p>
            <div className="mt-2.5"><RatingBar value={rec.overall_rating} /></div>
            <div className="mt-3"><RecommendationBadge value={rec.hiring_recommendation} /></div>
            <p className="mt-3 text-caption text-slate-600 leading-snug">{okJudges} independent judge{okJudges === 1 ? '' : 's'} · {rated} of {comps.length} competencies with evidence</p>
          </div>
          <div className="min-w-0 flex-1 space-y-4">
            <div>
              <p className="flex items-center gap-1.5 text-body font-semibold text-slate-900"><Scale size={15} className="text-brand-500" /> Why this recommendation</p>
              <ul className="mt-1.5 space-y-1 text-body text-slate-700">
                {(rec.reasons || []).map(r => <li key={r} className="flex gap-2"><span className="text-slate-500">·</span>{r}</li>)}
              </ul>
            </div>
            <div>
              <p className="text-body font-semibold text-slate-900">Summary</p>
              <p className="text-body text-slate-700 leading-relaxed mt-1">{rec.executive_summary}</p>
            </div>
            {(rec.strengths?.length > 0 || rec.concerns?.length > 0) && (
              <div className="grid sm:grid-cols-2 gap-4 text-body">
                {rec.strengths?.length > 0 && <div><p className="text-caption font-medium text-emerald-700 mb-1">Strengths</p>
                  <ul className="space-y-1.5 text-slate-600">{rec.strengths.map(s => <li key={s.text}>{s.text}<EvidenceRefs ids={s.evidence_ids} quotes={quotes} onShow={onShowAnswer} /></li>)}</ul></div>}
                {rec.concerns?.length > 0 && <div><p className="text-caption font-medium text-amber-700 mb-1">Concerns</p>
                  <ul className="space-y-1.5 text-slate-600">{rec.concerns.map(s => <li key={s.text}>{s.text}<EvidenceRefs ids={s.evidence_ids} quotes={quotes} onShow={onShowAnswer} /></li>)}</ul></div>}
              </div>
            )}
            {(review.length > 0 || integrity?.open > 0) && (
              <Notice tone="warning">
                <p className="font-medium">Look closely before deciding</p>
                <ul className="mt-1 list-disc pl-4 space-y-0.5">
                  {review.map(r => <li key={r}>{r}</li>)}
                  {integrity?.open > 0 && (
                    <li>
                      <button type="button" onClick={onShowIntegrity} className="text-left underline underline-offset-2 decoration-amber-700/40 hover:decoration-amber-900">
                        {integrity.open} integrity flag{integrity.open === 1 ? '' : 's'} to decide on
                      </button> (flags never change the rating)
                    </li>
                  )}
                </ul>
              </Notice>
            )}
          </div>
        </div>
        <div className="mt-5 pt-3.5 border-t hairline flex flex-wrap items-center gap-x-4 gap-y-1.5 text-caption text-slate-600">
          {v2.kit?.hash && <span className="inline-flex items-center gap-1"><Fingerprint size={12} /> {v2.kit.origin === 'general' ? 'General kit' : `Interview kit v${v2.kit.version}`} · <span className="font-mono">{v2.kit.hash.slice(0, 10)}</span></span>}
          <span className="inline-flex items-center gap-1.5">Judges:
            {judges.map(j => (
              <span key={j.judge} className="inline-flex items-center gap-1 font-mono text-micro" title={j.status === 'ok' ? `${j.dropped || 0} unverifiable quote(s) dropped` : j.error}>
                {j.status === 'ok' ? <CheckCircle2 size={11} className="text-emerald-600" /> : <CircleSlash size={11} className="text-rose-500" />}{(j.model || j.judge).replace(/^.*\//, '')}
              </span>
            ))}
          </span>
          <span>Rules: hire at {v2.rules?.hire_avg}/4 with every must-have at {v2.rules?.must_have_bar} or above</span>
          {v2.rules?.coding_share ? <span>Coding task: {Math.round(v2.rules.coding_share * 100)}% of the overall rating</span> : null}
          {share ? <span>Coding ratings: {Math.round(share * 100)}% tests, {100 - Math.round(share * 100)}% Defend answers; a gap of {v2.rules.explanation_gap} points goes to a person</span> : null}
        </div>
      </Card>

      <Card id="review-competencies" title={<>Competencies <span className="count ml-1.5 align-middle">{comps.length}</span></>} bodyClassName="divide-y divide-slate-100"
        actions={comps.length > 1 && (
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setOpen(allOpen ? new Set() : new Set(comps.map(c => c.competency_id)))}>
            {allOpen ? 'Hide all evidence' : 'Show all evidence'}
          </button>
        )}
        description={`Rated 1–4 against the interview kit's scale. Each rating from the conversation is the median of the judges who cited verifiable evidence${v2.coding ? `; the coding task’s are measured by hidden tests on the final code${v2.defend ? ', blended with the judges’ ratings of the candidate’s answers about that work' : ''}` : ''}.`}>
        {comps.map((c, i) => {
          const coding = c.source === 'coding';
          const [label, tone] = coding ? measured(c) : (CONFIDENCE[c.confidence] || CONFIDENCE.none);
          const votes = (c.votes || []).map(v => (v.rating == null ? '–' : v.rating)).join(' · ');
          const parts = c.parts || {};
          // What the judges made of the candidate's answers about their work, for a coding row.
          const defendWhy = coding ? c.defend_rationale || (c.basis === 'defend' && !(c.facts || []).length ? c.rationale : '') : '';
          // ...and of their answers about the code they read (Read), for a row no test measures.
          const readWhy = coding && (c.basis === 'read' || c.basis === 'read+defend') ? c.rationale : '';
          const isOpen = open.has(c.competency_id);
          const quoted = Math.min(c.evidence?.length || 0, 3);
          const hasMore = c.rating != null || (c.votes || []).length > 0 || quoted > 0;
          return (
            <React.Fragment key={c.competency_id}>
              {coding && comps[i - 1]?.source !== 'coding' && (
                <p className="px-5 py-2.5 bg-slate-50/80 flex items-center gap-1.5 text-caption text-slate-600">
                  <FlaskConical size={12} className="text-brand-500" /> {v2.defend || v2.read
                    ? `Coding task · hidden tests on the candidate’s final code, blended with independent judges’ ratings of their answers${v2.read ? ' about code they read without AI (Read)' : ''}${v2.read && v2.defend ? ' and' : ''}${v2.defend ? ' about their own work (Defend)' : ''}`
                    : 'Coding task · measured by the hidden tests on the candidate’s final code, no judges'}
                </p>
              )}
              <div className="px-5 py-4">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                  <p className="text-body font-medium text-slate-900 mr-auto">
                    {c.name}{c.must_have && <span className="eyebrow ml-2 text-brand-700">Must-have</span>}
                    {c.weight ? <span className="ml-2 text-caption font-normal text-slate-600 tabular-nums">weight {Math.round(c.weight * 100)}%</span> : null}
                  </p>
                  <span className="text-body font-semibold tabular-nums text-slate-800">{fmt(c.rating)}<span className="text-slate-500 font-normal">/4</span></span>
                  <RatingBar value={c.rating} />
                  <Pill tone={tone}>{label}</Pill>
                </div>
                {c.level_description && <p className="mt-2 text-ui text-slate-600"><span className="font-medium text-slate-700">Level {Math.round(c.rating)}:</span> {c.level_description}</p>}
                {coding ? (
                  <ul className="mt-1.5 space-y-0.5 text-ui text-slate-600">
                    {(c.facts || []).map(f => <li key={f} className="flex gap-2"><span className="text-slate-500">·</span>{f}</li>)}
                  </ul>
                ) : c.rationale && <p className="mt-1 text-ui text-slate-600"><span className="font-medium text-slate-700">Why:</span> {c.rationale}</p>}
                {readWhy && <p className="mt-1 text-ui text-slate-600"><span className="font-medium text-slate-700">From the Read answers:</span> {readWhy}</p>}
                {defendWhy && <p className="mt-1 text-ui text-slate-600"><span className="font-medium text-slate-700">From the Defend answers:</span> {defendWhy}</p>}
                {coding && c.confidence === 'low' && c.caveat && <p className="mt-1.5 text-ui text-amber-800">Uncertain: {c.caveat}.</p>}
                {c.rating == null && !coding && <p className="mt-2 text-ui text-slate-600">No judge found verifiable evidence for this in the transcript.</p>}
                {hasMore && (
                  <button type="button" onClick={() => toggle(c.competency_id)} aria-expanded={isOpen} aria-controls={`evidence-${c.competency_id}`}
                    className="mt-1.5 -ml-1.5 inline-flex items-center gap-1 h-7 px-1.5 rounded-md text-caption font-medium text-slate-600 hover:text-slate-950 hover:bg-slate-900/[0.05]">
                    <ChevronDown size={14} className={`transition-transform ${isOpen ? 'rotate-180' : ''}`} aria-hidden="true" />
                    {isOpen ? 'Hide evidence' : `Show evidence${quoted ? ` · ${quoted} quote${quoted === 1 ? '' : 's'}` : ''}`}
                  </button>
                )}
                {hasMore && isOpen && (
                  <div id={`evidence-${c.competency_id}`} className="mt-1 pl-3 border-l-2 border-slate-900/[0.07]">
                    {!coding && <p className="text-caption tabular-nums text-slate-600" title="Each judge's rating, in order">Judges: {votes || '—'}</p>}
                    {coding && parts.tests != null && parts.defend != null && (
                      <p className="text-caption tabular-nums text-slate-600">Tests {fmt(parts.tests)} · Defend answers {fmt(parts.defend)} → {fmt(c.rating)}{share ? ` (${Math.round(share * 100)}% tests)` : ''}</p>
                    )}
                    {coding && parts.read != null && parts.defend != null && (
                      <p className="text-caption tabular-nums text-slate-600">Read answers {fmt(parts.read)} · Defend answers {fmt(parts.defend)} → {fmt(c.rating)}{v2.rules?.read_share ? ` (${Math.round(v2.rules.read_share * 100)}% Read)` : ''}</p>
                    )}
                    {coding && c.votes?.length > 0 && <p className="mt-1 text-caption tabular-nums text-slate-600" title="Each judge's rating, in order">Judges of the {c.basis === 'read' ? 'Read' : c.basis === 'read+defend' ? 'Read and Defend' : 'Defend'} answers: {votes}</p>}
                    {coding && <ReplayMoments competencyId={c.competency_id} worked={worked} base={replayBase} />}
                    {c.evidence?.length > 0 && (
                      <ul className="mt-2 space-y-1.5">
                        {c.evidence.slice(0, 3).map(e => {
                          const span = parseEvidence(e.id);
                          return (
                            <li key={e.id} className="flex gap-2 text-ui text-slate-700">
                              <Quote size={12} className="mt-1 shrink-0 text-slate-300" />
                              <span>{span && <span className="mr-1.5"><AnswerChip turn={span.turn} span={span} quotes={[e.quote]} onShow={onShowAnswer} /></span>}{e.quote}</span>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                    {roomId && c.rating != null && (
                      <Verdict roomId={roomId} competency={c} value={verdicts[c.competency_id]}
                        onChange={v => setVerdicts(m => ({ ...m, [c.competency_id]: v }))} />
                    )}
                  </div>
                )}
              </div>
            </React.Fragment>
          );
        })}
      </Card>

      {v2.read?.questions?.length > 0 && (
        <Card id="stage-read" title="Reading the code" description="The Read stage: questions about code the candidate read without AI and couldn’t run. Separate judges rated the answers against what each question looks for.">
          <ol className="space-y-3">
            {v2.read.questions.map((rq, i) => (
              <li key={rq.id} className="flex gap-3">
                <span className="w-6 shrink-0 font-mono text-micro text-slate-500 pt-0.5">R{i + 1}</span>
                <div className="min-w-0">
                  <p className="text-ui text-slate-900">{rq.text}</p>
                  {rq.files?.length > 0 && <p className="mt-0.5 font-mono text-micro text-slate-600">{rq.files.join(' · ')}</p>}
                  {rq.looks_for?.length > 0 && <p className="mt-1 text-ui text-slate-600">A strong answer covers: {rq.looks_for.join('; ')}</p>}
                  {rq.turns?.length > 0 && (
                    <p className="mt-1 flex flex-wrap items-center gap-1.5 text-caption text-slate-600">
                      {rq.turns.length === 1 ? 'Their answer:' : `Their answers (${rq.turns.length}, with follow-ups):`}
                      {rq.turns.map(t => <AnswerChip key={t} turn={t} onShow={onShowAnswer} />)}
                    </p>
                  )}
                </div>
              </li>
            ))}
          </ol>
          {v2.read.judges?.length > 0 && (
            <p className="mt-4 pt-3 border-t hairline flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-slate-600">Judges of these answers:
              {v2.read.judges.map(j => (
                <span key={j.judge} className="inline-flex items-center gap-1 font-mono text-micro" title={j.status === 'ok' ? `${j.dropped || 0} unverifiable quote(s) dropped` : j.error}>
                  {j.status === 'ok' ? <CheckCircle2 size={11} className="text-emerald-600" /> : <CircleSlash size={11} className="text-rose-500" />}{(j.model || j.judge).replace(/^.*\//, '')}
                </span>
              ))}
            </p>
          )}
        </Card>
      )}

      {showDefend && v2.defend?.probes?.length > 0 && (
        <Card title="Questions about their work" description="The Defend stage: questions planned from the record of the candidate’s own coding work, each resting on the facts shown. Separate judges rated the answers against that record; the kit’s judges rated only the kit questions.">
          <DefendQuestions plan={v2.defend} replayBase={replayBase} />
          {v2.defend.judges?.length > 0 && (
            <p className="mt-4 pt-3 border-t hairline flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-slate-600">Judges of these answers:
              {v2.defend.judges.map(j => (
                <span key={j.judge} className="inline-flex items-center gap-1 font-mono text-micro" title={j.status === 'ok' ? `${j.dropped || 0} unverifiable quote(s) dropped` : j.error}>
                  {j.status === 'ok' ? <CheckCircle2 size={11} className="text-emerald-600" /> : <CircleSlash size={11} className="text-rose-500" />}{(j.model || j.judge).replace(/^.*\//, '')}
                </span>
              ))}
            </p>
          )}
        </Card>
      )}

      {(v2.next_round?.length > 0 || v2.claims?.length > 0) && (
        <Card id="review-next" title="Validate in the next round" description="Where this interview couldn't give a confident answer, and claims worth checking with the candidate.">
          <div className="space-y-4">
            {v2.next_round?.map(n => (
              <div key={n.competency_id} className="flex gap-3">
                <AlertTriangle size={15} className={`mt-0.5 shrink-0 ${n.must_have ? 'text-rose-500' : 'text-amber-500'}`} />
                <div className="min-w-0">
                  <p className="text-body font-medium text-slate-900">{n.name}{n.source === 'coding' && <span className="font-normal text-slate-600"> (coding task)</span>}{n.must_have && <span className="eyebrow ml-2 text-brand-700">Must-have</span>}</p>
                  <p className="text-ui text-slate-600">{n.why}</p>
                  {n.questions?.length > 0 && <ul className="mt-1 space-y-0.5 text-ui text-slate-700">{n.questions.map(q => <li key={q} className="flex gap-1.5"><ListChecks size={13} className="mt-0.5 shrink-0 text-slate-500" />{q}</li>)}</ul>}
                </div>
              </div>
            ))}
            {v2.claims?.length > 0 && (
              <div className="pt-1">
                <p className="text-caption font-medium text-slate-600 mb-1.5 flex items-center gap-1.5"><ShieldCheck size={13} /> Claims to check</p>
                <ul className="space-y-1 text-ui text-slate-700">
                  {v2.claims.slice(0, 6).map((c, i) => (
                    <li key={`${c.id}-${i}`}><span className="mr-1.5"><AnswerChip turn={c.turn} span={parseEvidence(c.id)} quotes={[c.quote]} onShow={onShowAnswer} /></span>{c.claim}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </Card>
      )}
    </>
  );
}
