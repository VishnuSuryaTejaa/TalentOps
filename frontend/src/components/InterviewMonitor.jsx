import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Eye, Clock, PhoneOff, Send, Loader2, XCircle, ArrowLeft, ArrowRight, CornerDownRight, Undo2, Lock, MessageSquarePlus, Check, Fingerprint, AlertTriangle } from 'lucide-react';
import { BrandMark } from './visuals';
import { api, ApiError } from '../lib/api';
import { assistantFacts, latestHypotheses } from './workspace/assistantFacts';
import { plannedBy } from './workspace/defendPlan';
import { CitedFact } from './workspace/DefendQuestions';
import { IntegrityLive } from './report/IntegrityPanel';
import { SetupLine } from './report/SetupSummary';
import { integrityReport } from './workspace/clients';
import { useLiveWorkspace } from './workspace/live';
import LiveWorkspace from './workspace/LiveWorkspace';

/*
 * Observer console for recruiters and hiring managers.
 *
 * Signed-in staff who open an interview link land here instead of the candidate lobby:
 * they never start the interview. They watch the live transcript and can leave notes for the
 * AI interviewer ("go deeper on X", "ask about Y"); the interviewer turns pending notes into its
 * next follow-up and each note shows where it was used. The candidate never sees them. The
 * questions themselves come from the job's approved interview kit, shown here as the plan.
 * During the coding exercise they watch the candidate's code as it changes (workspace/LiveWorkspace),
 * and notes shape the interviewer's questions about that work afterwards.
 *
 * Polls GET /api/rooms/:id/monitor (every few seconds while live) and, while the code is shown,
 * GET /api/rooms/:id/live (workspace/live.js); POST/DELETE notes, POST /api/rooms/:id/end to stop the interview.
 */

const SUGGESTIONS = [
  'Go deeper on their last answer',
  'Ask for a concrete example with numbers',
  'Move on to a new topic',
  'Ask how they tested it',
  'Ask what they would do differently',
  'Ask about their own part, not the team\'s',
];

// While they code, notes become guidance for the questions about their work (the Defend stage).
const FIX_SUGGESTIONS = [
  'Ask why they chose this fix',
  'Ask how they would test it further',
  'Ask about the assistant suggestion they used',
  'Ask what they would change with more time',
];

const FOLLOW_UP_REASON = {
  vague: 'the answer stayed general',
  missing_detail: 'a key point was missing',
  claim_to_check: 'checking a claim',
  team_note: "following your team's note",
  off_topic: 'bringing it back on topic',
  team_only: 'asking for their own part',
  hypothetical: 'asking for a real example',
};

function turnLabel(t, ...rest) {
  return baseTurnLabel(t, ...rest) + (t.speaker === 'candidate' && t.mode === 'typed' ? ' · typed' : '');
}

function baseTurnLabel(t, firstOfTurn, name, total, defendTotal, readIds = []) {
  if (t.stage === 'close') return t.speaker === 'candidate' ? `${name} · their question` : 'Interviewer · their questions';
  if (t.stage === 'fix') return t.speaker === 'candidate' ? `${name} · during the coding exercise` : 'Interviewer · coding exercise';
  if (t.stage === 'read') {
    // Numbered by position, as in the Read panel and the report ("R1" is the first question Read asked).
    const pos = readIds.indexOf(t.read_q);
    const rq = pos >= 0 ? `R${pos + 1}` : t.read_q || '';
    if (t.speaker === 'candidate') return `${name} · answer about the code${rq ? ` · ${rq}` : ''}`;
    if (t.kind === 'follow_up') return `Interviewer · follow-up on ${rq}${FOLLOW_UP_REASON[t.reason] ? ` · ${FOLLOW_UP_REASON[t.reason]}` : ''}`;
    return `Interviewer · about the code · ${rq}${readIds.length ? ` of ${readIds.length}` : ''}`;
  }
  if (t.stage === 'defend') {
    if (t.speaker === 'candidate') return `${name} · answer about their work${t.probe ? ` · ${t.probe}` : ''}`;
    if (t.kind === 'follow_up') return `Interviewer · follow-up on ${t.probe}${FOLLOW_UP_REASON[t.reason] ? ` · ${FOLLOW_UP_REASON[t.reason]}` : ''}`;
    return `Interviewer · about their work · ${t.probe}${defendTotal ? ` of ${defendTotal}` : ''}`;
  }
  if (t.speaker === 'candidate') return t.kit_q ? `${name} · answer · Q${t.kit_q}` : `${name} · answer ${t.turn}`;
  if (t.kind === 'closing') return 'Interviewer · closing';
  if (t.kind === 'follow_up') return `Interviewer · follow-up on Q${t.kit_q}${FOLLOW_UP_REASON[t.reason] ? ` · ${FOLLOW_UP_REASON[t.reason]}` : ''}`;
  if (t.kind === 'question') return `Interviewer · question ${t.kit_q} of ${total}`;
  return firstOfTurn ? `Interviewer · question ${t.turn}` : 'Interviewer';
}

const LEVEL = { none: ['No evidence', 0], thin: ['Thin', 1], solid: ['Solid', 2], strong: ['Strong', 3] };
const FLAG_LABEL = {
  no_experience: 'No direct experience',
  team_only: "Team's work, not their own part",
  hypothetical: 'Hypothetical, not real experience',
  off_topic: 'Off topic',
};

/** How well each competency has been measured so far (not how good the candidate is). */
function CoverageMeter({ rows, started }) {
  if (!rows.length) return null;
  return (
    <div className="px-6 pt-4 pb-4 border-b border-white/[0.07]">
      <p className="eyebrow text-cream/60 flex items-center justify-between gap-3">
        <span>Evidence so far</span>
        <span className="normal-case font-normal tracking-normal font-sans text-micro text-cream/60">how well each skill is measured</span>
      </p>
      <ul className="mt-3 space-y-2">
        {rows.map(r => {
          const [label, n] = LEVEL[r.level] || LEVEL.none;
          const tone = n === 0 ? (r.must_have && started ? 'text-rose-300' : 'text-cream/60') : n === 1 ? 'text-amber-300' : 'text-emerald-300';
          return (
            <li key={r.id} className="grid grid-cols-[1fr_auto] gap-x-3 items-center text-caption"
              title={r.evidence?.[0]?.quote ? `Strongest evidence: “${r.evidence[0].quote}”` : 'No evidence yet'}>
              <span className="flex items-center gap-1.5 min-w-0 text-cream/80">
                <span className="truncate">{r.name}</span>
                {r.must_have && <span className="eyebrow shrink-0 text-brand-400">must</span>}
              </span>
              <span className="flex items-center gap-2">
                <span className="flex gap-[3px]">{[1, 2, 3].map(k => <span key={k} className={`h-1.5 w-4 ${k <= n ? (n >= 2 ? 'bg-emerald-400' : 'bg-amber-400') : 'bg-white/10'}`} />)}</span>
                <span className={`eyebrow w-[88px] whitespace-nowrap text-right ${tone}`}>{label}</span>
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** What one answer showed: competencies with how informative the evidence is, claims, flags. */
function AnswerEvidence({ a }) {
  if (!a) return null;
  if (a.status !== 'ok') return <p className="mt-2 text-caption text-cream/60">Evidence tags unavailable for this answer</p>;
  return (
    <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
      {a.evidence.length === 0 && <span className="text-caption text-cream/60">No clear evidence in this answer</span>}
      {a.evidence.map(e => (
        <span key={`${e.competency_id}-${e.id}`} title={`“${e.quote}”`} className="inline-flex items-center gap-1.5 border border-white/10 px-2 py-0.5 text-caption text-cream/80">
          {e.name}
          <span className="flex gap-[2px]" aria-label={`evidence strength ${e.strength} of 3`}>{[1, 2, 3].map(k => <span key={k} className={`w-1 h-1 rounded-full ${k <= e.strength ? 'bg-emerald-400' : 'bg-white/15'}`} />)}</span>
        </span>
      ))}
      {a.flags.map(f => <span key={f} className="px-2 py-0.5 text-micro text-amber-300 bg-amber-400/10 border border-amber-400/20">{FLAG_LABEL[f] || f}</span>)}
      {a.claims.map((c, i) => <span key={`claim-${i}-${c.id}`} title={`“${c.quote}”`} className="px-2 py-0.5 text-micro text-signal-300 bg-signal-500/10 border border-signal-400/20">Claim to check: {c.claim}</span>)}
    </div>
  );
}

/** The approved kit questions for this interview: done, current, upcoming. */
function PlanList({ plan, index, started, kind, followUps, kit }) {
  if (!plan.length) return null;
  return (
    <div className="mt-5 border-t border-white/[0.08] pt-4">
      <p className="eyebrow text-cream/60 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span>Interview plan</span>
        {kit && <span className="normal-case font-normal tracking-normal font-sans text-caption text-cream/60">
          {kit.origin === 'general' ? 'General kit' : `Kit v${kit.version}`}{kit.approved_by && kit.origin !== 'general' ? `, approved by ${kit.approved_by}` : ''} · up to {kit.max_follow_ups} follow-up{kit.max_follow_ups === 1 ? '' : 's'} each
        </span>}
        {kit?.hash && <span className="inline-flex items-center gap-1 normal-case font-normal tracking-normal" title="Fingerprint of the frozen kit this interview uses"><Fingerprint size={11} />{kit.hash.slice(0, 10)}</span>}
      </p>
      <ol className="mt-3 space-y-1.5">
        {plan.map((p, i) => {
          const done = started && i < index;
          const current = started && i === index;
          return (
            <li key={p.qid} className={`grid grid-cols-[20px_34px_1fr] gap-2 items-start text-ui ${current ? 'text-cream' : done ? 'text-cream/60' : 'text-cream/60'}`}>
              <span className="pt-[3px]">{done ? <Check size={12} className="text-emerald-400" /> : current ? <span className="block w-2 h-2 mt-[3px] rounded-full bg-brand-500 animate-pulse" /> : <span className="block w-2 h-2 mt-[3px] rounded-full border border-cream/25" />}</span>
              <span className="font-mono text-micro pt-[2px]">Q{i + 1}</span>
              <span className="min-w-0">
                <span className={current ? '' : 'line-clamp-1'}>{p.text}</span>
                <span className="eyebrow block text-cream/60 mt-0.5">
                  {p.competencies.join(' · ')}{p.kind === 'resume' ? ' · from resume' : ''}{current && kind === 'follow_up' ? ` · follow-up ${followUps}` : ''}
                </span>
              </span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

const STAGE_END = {
  required_done: 'finished', candidate_done: 'candidate was done', time_up: 'time ran out', turn_cap: 'question limit',
  no_time: 'no time left', not_available: 'not available yet', completed: 'finished', candidate_ended: 'ended by the candidate',
  recruiter_ended: 'ended by the hiring team', abandoned: 'candidate left', no_response: 'no response',
};

// The interview's stages (app/rooms/stages.py): planned minutes, the live clock, and how each one ended.
function StageStrip({ stages, template, elapsed }) {
  if (!stages?.length) return null;
  return (
    <div className="mt-5 border-t border-white/[0.08] pt-4">
      <p className="eyebrow text-cream/60 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span>Stages</span>
        {template?.name && <span className="normal-case font-normal tracking-normal font-sans text-caption text-cream/60">{template.name}</span>}
        {template?.fallback_from && <span className="normal-case font-normal tracking-normal font-sans text-caption text-signal-300">Scheduled as {template.fallback_name || template.fallback_from}, which needs the coding workspace, so it runs as Q&A</span>}
      </p>
      <ol className="mt-3 flex gap-1.5">
        {stages.map(s => {
          const active = s.status === 'active';
          const left = active && s.remaining_s != null ? s.remaining_s - elapsed : null;
          return (
            <li key={s.id} style={{ flexGrow: Math.max(1, s.minutes) }} aria-current={active ? 'step' : undefined}
              className={`min-w-[96px] basis-0 border-t-2 pt-2 ${active ? 'border-brand-500' : s.status === 'done' ? 'border-emerald-400/60' : 'border-white/15'}`}>
              <p className={`text-ui ${active ? 'text-cream' : s.status === 'pending' ? 'text-cream/60' : 'text-cream/60'}`}>
                {s.label}{!s.scored && <span className="text-cream/60"> · not scored</span>}
              </p>
              <p className="eyebrow text-cream/60 mt-0.5">
                {active && left != null ? `${clock(left)} left` : s.status === 'done' ? `${clock(s.used_s)} · ${STAGE_END[s.end_reason] || s.end_reason}` : s.status === 'skipped' ? 'skipped' : `${s.minutes} min`}
                {active && s.carry_s > 0 ? ` · +${clock(s.carry_s)} rolled over` : ''}
              </p>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

// The Read stage for observers: the questions about the code, the files each points at, what a strong answer
// covers, and how far the interviewer has got. The candidate reads the code without AI and talks it through.
function ReadPanel({ read }) {
  if (!read?.questions?.length) return null;
  const index = read.index || 0;
  return (
    <div className="mt-5 border-t border-white/[0.08] pt-4">
      <p className="eyebrow text-cream/60 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span>Reading the code</span>
        <span className="normal-case font-normal tracking-normal font-sans text-caption text-cream/60">Read only, no AI. They explain what they see.</span>
      </p>
      <ol className="mt-3 space-y-2">
        {read.questions.map((rq, i) => {
          const current = read.active && i === index;
          const done = i < index || (!read.active && i === index && rq.answers > 0);
          const missed = !read.active && !done ? (i === index ? 'not answered' : 'not reached') : '';
          const followUps = (read.decisions || []).filter(d => d.read_q === rq.id && d.action === 'follow_up').length;
          return (
            <li key={rq.id} className={`grid grid-cols-[20px_34px_1fr] gap-2 items-start text-ui ${current ? 'text-cream' : done ? 'text-cream/60' : 'text-cream/60'}`}>
              <span className="pt-[3px]">{done ? <Check size={12} className="text-emerald-400" /> : current ? <span className="block w-2 h-2 mt-[3px] rounded-full bg-brand-500 animate-pulse" /> : <span className="block w-2 h-2 mt-[3px] rounded-full border border-cream/25" />}</span>
              <span className="font-mono text-micro pt-[2px]">R{i + 1}</span>
              <span className="min-w-0">
                <span className={current ? '' : 'line-clamp-1'}>{rq.text}</span>
                <span className="block font-mono text-micro text-cream/60 mt-0.5">
                  {rq.files?.length ? rq.files.join(' · ') : 'the whole service'}
                  {followUps ? ` · ${followUps} follow-up${followUps > 1 ? 's' : ''}` : ''}{missed ? ` · ${missed}` : ''}
                </span>
                {current && rq.looks_for?.length > 0 && <span className="block mt-1.5 text-caption text-cream/60">A strong answer covers: {rq.looks_for.join('; ')}</span>}
              </span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

// The coding stages for observers: which bug is behind each ticket, the feature and its plan, and what the
// candidate has done.
const TICKET_LABEL = { active: 'working on it', done: 'fixed', timed_out: 'time box ended', skipped: 'not finished', not_reached: 'not reached', locked: 'not open yet' };
const FEATURE_LABEL = { ...TICKET_LABEL, active: 'building it', done: 'accepted', timed_out: 'time ran out' };
const checkVerdict = r => r.accepted ? 'accepted' : r.started === false ? 'the service didn’t start' : `${r.checks} of ${r.of} checks pass`;
function FixPanel({ fix }) {
  if (!fix) return null;
  const tests = fix.runs.filter(r => r.kind === 'tests');
  const submits = fix.runs.filter(r => r.kind === 'submit' && r.feature == null);
  const checks = fix.runs.filter(r => r.kind === 'submit' && r.feature != null);
  const last = tests[tests.length - 1];
  const feature = fix.feature;
  return (
    <div className="mt-5 border-t border-white/[0.08] pt-4">
      <p className="eyebrow text-cream/60 flex flex-wrap gap-x-3">
        <span>Coding exercise</span><span className="normal-case font-normal tracking-normal font-sans text-caption text-cream/60">{fix.task.title}</span>
      </p>
      <ol className="mt-3 space-y-1.5">
        {fix.tickets.map(t => (
          <li key={t.n} className="grid grid-cols-[34px_1fr_auto] gap-2 text-ui items-start">
            <span className="font-mono text-micro text-cream/60 pt-[2px]">T{t.n}</span>
            <span className={t.status === 'active' ? 'text-cream' : 'text-cream/60'}>{t.ticket_title}<span className="block text-caption text-cream/60 mt-0.5">Bug: {t.bug_title} · difficulty {t.difficulty}</span></span>
            <span className={`eyebrow pt-[3px] ${t.status === 'done' ? 'text-emerald-300' : t.status === 'active' ? 'text-signal-300' : 'text-cream/60'}`}>{TICKET_LABEL[t.status] || t.status}</span>
          </li>
        ))}
        {feature && (
          <li className="grid grid-cols-[34px_1fr_auto] gap-2 text-ui items-start">
            <span className="font-mono text-micro text-cream/60 pt-[2px]">F</span>
            <span className={feature.status === 'active' ? 'text-cream' : 'text-cream/60'}>{feature.title || 'The feature'}<span className="block text-caption text-cream/60 mt-0.5">Feature · {checks.length ? `checked ${checks.length}× · last: ${checkVerdict(checks[checks.length - 1])}` : 'not checked yet'}</span></span>
            <span className={`eyebrow pt-[3px] ${feature.status === 'done' ? 'text-emerald-300' : feature.status === 'active' ? 'text-signal-300' : 'text-cream/60'}`}>{FEATURE_LABEL[feature.status] || feature.status}</span>
          </li>
        )}
      </ol>
      {feature && (feature.plan
        ? <p className="mt-2 text-caption text-cream/60 whitespace-pre-line"><span className="font-mono text-micro text-cream/60 mr-1.5">Plan{feature.plans > 1 ? ` · version ${feature.plans}` : ''}</span>{feature.plan}</p>
        : feature.status === 'active' && <p className="mt-2 text-caption text-cream/60">No plan yet. The assistant waits for it, and so does the feature check.</p>)}
      <p className="mt-3 text-caption text-cream/60">
        {tests.length ? `Ran the tests ${tests.length === 1 ? 'once' : tests.length === 2 ? 'twice' : `${tests.length} times`}` : 'No test runs yet'}{last ?` (last: ${last.passed} of ${last.total} passed)` : ''} · submitted {submits.length} fix{submits.length === 1 ? '' : 'es'}{submits.some(r => r.regressions) ? ' · one broke something else' : ''}
        {fix.final?.changed?.length ? ` · changed ${fix.final.changed.join(', ')}` : ''}
      </p>
      {fix.assistant && <p className="mt-1.5 text-caption text-signal-100/70">{assistantFacts(fix.assistant).join(' ')}</p>}
      {latestHypotheses(fix.assistant).map(h => (
        <p key={h.ticket} className="mt-1 text-caption text-cream/60"><span className="font-mono text-micro text-cream/60 mr-1.5">T{h.ticket}</span>Hypothesis: “{h.text}”</p>
      ))}
    </div>
  );
}

// The Defend stage for observers: the questions planned from the record of the candidate's own work, the
// facts each one cites (the candidate never sees the record), and how far the interviewer has got.
const PROBE_KIND = { work: 'their code', build: 'the feature', testing: 'testing', assistant: 'AI assistant', process: 'how they worked', scenario: 'judgment scenario' };
function DefendPanel({ defend }) {
  if (!defend?.probes?.length) return null;
  const names = defend.competency_names || {};
  return (
    <div className="mt-5 border-t border-white/[0.08] pt-4">
      <p className="eyebrow text-cream/60 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span>Questions about their work</span>
        <span className={`normal-case font-normal tracking-normal font-sans text-caption ${defend.by === 'model' ? 'text-cream/60' : 'text-signal-300'}`}>{plannedBy(defend)} The candidate never sees the record.</span>
      </p>
      <ol className="mt-3 space-y-2">
        {defend.probes.map((p, i) => {
          const current = defend.active && i === defend.index;
          const done = i < defend.index || (!defend.active && i === defend.index && p.answers > 0);
          const missed = !defend.active && !done ? (i === defend.index ? 'not answered' : 'not reached') : '';
          const followUps = (defend.decisions || []).filter(d => d.probe === p.id && d.action === 'follow_up').length;
          return (
            <li key={p.id} className={`grid grid-cols-[20px_34px_1fr] gap-2 items-start text-ui ${current ? 'text-cream' : done ? 'text-cream/60' : 'text-cream/60'}`}>
              <span className="pt-[3px]">{done ? <Check size={12} className="text-emerald-400" /> : current ? <span className="block w-2 h-2 mt-[3px] rounded-full bg-brand-500 animate-pulse" /> : <span className="block w-2 h-2 mt-[3px] rounded-full border border-cream/25" />}</span>
              <span className="font-mono text-micro pt-[2px]">{p.id}</span>
              <span className="min-w-0">
                <span className={current ? '' : 'line-clamp-1'}>{p.text}</span>
                <span className="eyebrow block text-cream/60 mt-0.5">
                  {[PROBE_KIND[p.kind] || p.kind, ...(p.competencies || []).map(c => names[c] || c)].join(' · ')}
                  {followUps ? ` · ${followUps} follow-up${followUps > 1 ? 's' : ''}` : ''}{missed ? ` · ${missed}` : ''}
                </span>
                {current && p.looks_for?.length > 0 && <span className="block mt-1.5 text-caption text-cream/60">A strong answer covers: {p.looks_for.join('; ')}</span>}
                {current
                  ? <ul className="mt-1.5 space-y-1">{p.cites.map(c => <CitedFact key={c.id} fact={c} dark />)}</ul>
                  : p.cites?.length > 0 && <span className="mt-1 flex flex-wrap gap-1">{p.cites.map(c => <span key={c.id} title={c.text} className="px-1.5 font-mono text-micro text-signal-300/80 border border-signal-400/20">{c.id}</span>)}</span>}
              </span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

const ROLE_LABEL = { recruiter: 'Recruiter', hiring_manager: 'Hiring manager', admin: 'Admin' };
const ENDED = ['COMPLETED', 'EVALUATION_COMPLETE', 'EVALUATION_FAILED', 'USER_ENDED', 'CANCELLED', 'MISSED'];

function clock(totalSeconds) {
  const s = Math.max(0, Math.floor(totalSeconds || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, '0');
  if (h >= 24) return `${Math.floor(h / 24)}d ${h % 24}h`;
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}

function when(iso) {
  if (!iso) return '';
  return new Date(iso).toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function ago(iso, now) {
  if (!iso) return '';
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 10) return 'just now';
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  return new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
}

const END_REASON = {
  completed: 'All questions were asked',
  candidate_ended: 'The candidate ended the interview',
  no_response: 'The candidate stopped responding',
  time_up: 'Time ran out',
  abandoned: 'The candidate left and didn\'t come back',
  consent_denied: 'The candidate declined consent',
  recruiter_ended: 'Ended by the hiring team',
};

export default function InterviewMonitor({ roomId }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);       // { status, message }
  const [me, setMe] = useState(null);
  const [now, setNow] = useState(Date.now());
  const [fetchedAt, setFetchedAt] = useState(Date.now());
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [flash, setFlash] = useState(null);       // { tone, text }
  const [ending, setEnding] = useState(false);
  const [picked, setPicked] = useState({ stage: null, tab: null });   // the observer's tab, for one stage
  const scrollRef = useRef(null);
  const stickRef = useRef(true);
  const tabsRef = useRef(null);
  const columnRef = useRef(null);

  const load = useCallback(async () => {
    try {
      const d = await api(`/api/rooms/${roomId}/monitor`);
      setData(d); setFetchedAt(Date.now()); setError(null);
    } catch (e) {
      setError({ status: e instanceof ApiError ? e.status : 0, message: e.message });
    }
  }, [roomId]);

  useEffect(() => { load(); api('/api/auth/me').then(r => setMe(r.user)).catch(() => {}); }, [load]);
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);

  const status = data?.status;
  const live = status === 'ACTIVE';
  const ended = ENDED.includes(status);
  const evalDone = ['complete', 'skipped_no_answers', 'failed'].includes(data?.evaluation_status);

  // Poll fast while live, slower while waiting, and stop once the evaluation has settled.
  useEffect(() => {
    if (error?.status === 401 || error?.status === 403 || error?.status === 404) return undefined;
    if (ended && evalDone) return undefined;
    const ms = live ? 2500 : ended ? 8000 : 5000;
    const t = setInterval(() => { if (document.visibilityState === 'visible') load(); }, ms);
    return () => clearInterval(t);
  }, [live, ended, evalDone, error, load]);

  useEffect(() => { document.title = data ? `Observing · ${data.candidate_name} · TalentOps` : 'Observing · TalentOps'; }, [data]);

  // The integrity monitor's flags so far (app/rooms/integrity.py): every 10 s while live, once after.
  const [integrity, setIntegrity] = useState(null);
  useEffect(() => {
    if (!live && !ended) return undefined;
    let alive = true;
    const get = () => integrityReport(roomId).then(d => alive && setIntegrity(d)).catch(() => {});
    get();
    const t = live ? setInterval(() => { if (document.visibilityState === 'visible') get(); }, 10_000) : null;
    return () => { alive = false; if (t) clearInterval(t); };
  }, [roomId, live, ended]);

  const transcript = data?.session?.transcript || [];
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stickRef.current) el.scrollTop = el.scrollHeight;
  }, [transcript.length, data?.session?.thinking]);
  const onScroll = () => {
    const el = scrollRef.current;
    if (el) stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  const notes = data?.notes || [];
  const notesByTurn = useMemo(() => {
    const m = {};
    notes.filter(n => n.status === 'applied').forEach(n => { (m[n.applied_turn] = m[n.applied_turn] || []).push(n); });
    return m;
  }, [notes]);
  const pending = notes.filter(n => n.status === 'pending');

  const sendNote = async (e) => {
    e?.preventDefault();
    const text = draft.trim();
    if (!text || sending) return;
    setSending(true); setFlash(null);
    try {
      await api(`/api/rooms/${roomId}/notes`, { method: 'POST', body: { text } });
      setDraft('');
      setFlash({ tone: 'ok', text: inFix ? 'Sent. The interviewer will use it in its questions about their work.'
        : live ? 'Sent. The interviewer will use it in the next question.' : 'Saved. The interviewer will use it in the first question.' });
      load();
    } catch (err) {
      setFlash({ tone: 'error', text: err.message });
    } finally { setSending(false); }
  };

  const withdraw = async (id) => {
    try { await api(`/api/rooms/${roomId}/notes/${id}`, { method: 'DELETE' }); load(); }
    catch (err) { setFlash({ tone: 'error', text: err.message }); load(); }
  };

  const endInterview = async () => {
    if (!window.confirm(`End the interview with ${data?.candidate_name}? The answers so far will be evaluated.`)) return;
    setEnding(true);
    try {
      const who = me?.role === 'hiring_manager' ? 'hiring_manager' : 'recruiter';
      await api(`/api/rooms/${roomId}/end?ended_by=${who}`, { method: 'POST' });
      await load();
    } catch (err) { setFlash({ tone: 'error', text: err.message }); } finally { setEnding(false); }
  };

  const remaining = data?.session?.remaining_seconds != null ? data.session.remaining_seconds - (now - fetchedAt) / 1000 : null;
  const plan = data?.session?.plan || [];
  const coverageRows = data?.session?.coverage || [];
  const assessmentByTurn = Object.fromEntries((data?.session?.assessments || []).map(a => [a.turn, a]));
  const kitMode = plan.length > 0;
  const inClose = data?.session?.stage?.type === 'close';
  const inFix = ['fix', 'build'].includes(data?.session?.stage?.type);          // either coding stage
  const inRead = data?.session?.stage?.type === 'read';
  const inDefend = data?.session?.stage?.type === 'defend';
  const defend = data?.session?.defend;
  const defendN = defend?.probes?.length || 0;
  const read = data?.session?.read;
  const readN = read?.questions?.length || 0;
  const readIds = (read?.questions || []).map(q => q.id);
  // While the coding stage hands over, the interviewer is planning its questions about the candidate's work.
  const planning = inFix && data?.session?.thinking_about === 'next_stage';
  const started = data?.session?.state && data.session.state !== 'NOT_STARTED';
  const q = kitMode ? (started ? (data.session.plan_index || 0) + 1 : 0) : (data?.session?.turn || 0);
  const maxQ = kitMode ? plan.length : (data?.session?.max_questions || 0);
  const progress = inDefend && defendN ? { label: 'Work', q: (defend.index || 0) + 1, max: defendN }
    : inRead && readN ? { label: 'Read', q: Math.min((read.index || 0) + 1, readN), max: readN } : { label: 'Q', q, max: maxQ };
  // Note ideas that target competencies with no evidence yet (must-haves first).
  const gapSuggestions = started && !['COMPLETED', 'CANCELLED'].includes(data?.status)
    ? [...coverageRows].filter(r => r.level === 'none').sort((x, y) => Number(y.must_have) - Number(x.must_have)).slice(0, 2)
      .map(r => `Ask for a concrete example of ${r.name.toLowerCase()}`)
    : [];
  // The coding stage mirrored from the candidate's workspace (build item 16): a tab beside the transcript
  // while the interview is live, in front while they code.
  const stageList = data?.session?.stages;
  const workStages = useMemo(() => (stageList || []).filter(s => s.type === 'fix' || s.type === 'build'), [stageList]);
  const fixStage = workStages.find(s => s.started_at) || workStages[0];
  const defendAhead = (stageList || []).some(s => s.type === 'defend' && s.status === 'pending');
  const hasCode = live && Boolean(data?.session?.fix);
  const stageId = data?.session?.stage?.id;
  const tab = hasCode ? (picked.stage === stageId && picked.tab) || (inFix ? 'code' : 'transcript') : 'transcript';
  const { mirror, error: mirrorError } = useLiveWorkspace(roomId, { on: tab === 'code', live: inFix });
  const stageLog = data?.session?.stage_log;
  const workIds = workStages.map(s => s.id).join(' ');
  const fixLog = useMemo(() => {
    const ids = new Set(workIds.split(' '));
    return (stageLog || []).filter(entry => ids.has(entry.stage));
  }, [stageLog, workIds]);
  // Switching between their code and the transcript, or the coding stage starting or ending: the chosen
  // view right below the details, the transcript at its latest line. Only the column scrolls (on narrow
  // screens, the page): the page frame hides its overflow but could still be scrolled.
  useEffect(() => {
    const column = columnRef.current, tabs = tabsRef.current;
    if (!hasCode || !column || !tabs) return;
    if (getComputedStyle(column).overflowY === 'auto') column.scrollTop += tabs.getBoundingClientRect().top - column.getBoundingClientRect().top;
    else window.scrollBy(0, tabs.getBoundingClientRect().top);
    const list = scrollRef.current;
    if (tab === 'transcript' && list) { stickRef.current = true; list.scrollTop = list.scrollHeight; }
  }, [tab, hasCode]);
  const reviewHref = me?.role === 'recruiter' ? '/recruiter/interviews' : `/manager/review/${roomId}`;
  const homeHref = me?.role === 'recruiter' ? '/recruiter' : me?.role === 'admin' ? '/admin' : '/manager';

  /* ── access problems ─────────────────────────────────────────────────── */
  if (error && !data) {
    const signIn = error.status === 401;
    return (
      <Shell roomId={roomId}>
        <div className="m-auto max-w-md w-full px-6 text-center animate-fade-up">
          {signIn ? <Lock size={34} strokeWidth={1.5} className="mx-auto text-signal-300" /> : <XCircle size={34} strokeWidth={1.5} className="mx-auto text-rose-400" />}
          <p className="eyebrow mt-6 text-cream/60">{signIn ? 'Observer access' : 'Room unavailable'}</p>
          <h1 className="display text-page-lg mt-3">{signIn ? 'Sign in to observe this interview.' : error.status === 404 ? 'This interview link is not valid.' : "We can't open this room."}</h1>
          <p className="mt-4 text-body text-cream/60">{signIn ? 'Your staff session has expired.' : error.message}</p>
          <div className="mt-8 flex flex-col gap-3">
            {signIn && <a href={`/login?next=${encodeURIComponent(`/interview/${roomId}`)}`} className="cta"><span className="flex-1">Sign in</span><span><ArrowRight size={16} /></span></a>}
            {(signIn || error.status === 403) && <a href={`/interview/${roomId}?as=candidate`} className="text-ui text-cream/60 hover:text-cream underline underline-offset-4">I'm the candidate</a>}
          </div>
        </div>
      </Shell>
    );
  }

  if (!data) {
    return (
      <Shell roomId={roomId}>
        <div className="m-auto flex items-center gap-3"><Loader2 size={16} className="animate-spin text-cream/60" /><span className="eyebrow text-cream/60">Opening observer view</span></div>
      </Shell>
    );
  }

  const opensAt = data.join_window?.opens_at ? new Date(data.join_window.opens_at).getTime() : null;

  return (
    <Shell roomId={roomId} title={data.role_title} right={
      <div className="flex items-center gap-3 sm:gap-5">
        <StatusPill status={status} thinking={data.session.thinking} />
        {live && progress.max > 0 && (
          <div className="hidden md:flex items-center gap-3">
            <span className="whitespace-nowrap text-caption text-cream/60">{progress.label} {Math.max(progress.q, 1)} of {progress.max}</span>
            <span className="flex gap-1">{Array.from({ length: progress.max }, (_, i) => <span key={i} className={`h-1 w-4 ${i < progress.q ? 'bg-brand-500' : 'bg-white/12'}`} />)}</span>
          </div>
        )}
        {live && remaining != null && <span className="font-mono text-caption tabular-nums text-cream/80 flex items-center gap-1.5"><Clock size={12} className="text-cream/60" />{clock(remaining)}</span>}
        {(live || status === 'WAITING') && (
          <button type="button" onClick={endInterview} disabled={ending} className="h-8 px-3 inline-flex items-center gap-1.5 border border-rose-400/40 text-rose-300 hover:bg-rose-500 hover:text-white hover:border-rose-500 text-caption font-medium transition-colors disabled:opacity-40">
            {ending ? <Loader2 size={13} className="animate-spin" /> : <PhoneOff size={13} />} End
          </button>
        )}
      </div>
    }>
      <div className="relative z-10 flex items-center gap-2.5 px-4 sm:px-8 py-2.5 border-b border-white/[0.07] bg-signal-500/[0.06] text-ui text-cream/80">
        <Eye size={14} className="text-signal-300 shrink-0" />
        <span className="flex-1">You're observing{me ? ` as ${me.name} (${ROLE_LABEL[me.role] || me.role})` : ''}. The candidate can't see or hear you, and never sees your notes.</span>
        <a href={homeHref} className="hidden sm:inline-flex items-center gap-1 text-ui font-medium text-cream/60 hover:text-cream"><ArrowLeft size={12} /> Dashboard</a>
      </div>

      <div className="relative z-10 flex-1 grid lg:grid-cols-[1fr_400px] lg:grid-rows-[minmax(0,1fr)] min-h-0 lg:max-h-[calc(100vh-6.5rem)]">
        {/* ── left: what's happening ─────────────────────────────────────── */}
        <section ref={columnRef} className="flex flex-col min-h-0 lg:overflow-y-auto">
          <div className="px-6 sm:px-10 pt-8 pb-5 border-b border-white/[0.07]">
            <p className="eyebrow text-signal-300">Observer / {data.role_title}</p>
            <h1 className="display text-page sm:text-display-s mt-3">{data.candidate_name}</h1>
            <dl className="mt-5 grid grid-cols-2 sm:grid-cols-4 gap-y-3 border-t border-white/[0.08] pt-4">
              {[
                ['Scheduled', when(data.slot_iso) || 'Any time'],
                ['Length', `${data.length_minutes || data.duration_minutes} min${data.accommodations?.extra_time ? ', with extra time' : ''}`],
                kitMode ? ['Questions', live ? (inDefend && defendN ? `${progress.q} of ${defendN} about their work` : inRead && readN ? `${progress.q} of ${readN} about the code` : `${q} of ${maxQ}`) : started ? `${data.session.answered} answers` : `${maxQ} planned`] : ['Answered', `${data.session.answered} of ${maxQ}`],
                ['Last activity', live ? ago(data.session.last_activity, now) : ended ? 'Ended' : 'Not started'],
              ].map(([k, v]) => (
                <div key={k} className="pr-3">
                  <dt className="eyebrow text-cream/60">{k}</dt>
                  <dd className="mt-1 text-ui text-cream">{v}</dd>
                </div>
              ))}
            </dl>
            <SetupLine accommodations={data.accommodations} preflight={data.preflight} answerMode={data.session.answer_mode}
              typedReason={data.session.typed_reason} typedAnswers={transcript.filter(t => t.speaker === 'candidate' && t.mode === 'typed').length} />
            <StageStrip stages={data.session.stages} template={data.session.template} elapsed={(now - fetchedAt) / 1000} />
            <ReadPanel read={read} />
            <FixPanel fix={data.session.fix} />
            <DefendPanel defend={defend} />
            <IntegrityLive report={integrity} />
            <PlanList plan={plan} index={inClose || inRead || inFix || inDefend ? plan.length : (data.session.plan_index || 0) + (ended ? 1 : 0)} started={started} kind={data.session.current_kind}
              followUps={data.session.follow_ups_used || 0} kit={data.kit} />
          </div>

          {hasCode && (
            <div ref={tabsRef} role="tablist" aria-label="What to watch" className="sticky top-0 z-20 flex items-center gap-1 px-6 sm:px-10 border-b border-white/[0.07] bg-ink">
              {[['code', 'Their code'], ['transcript', 'Transcript']].map(([key, label]) => (
                <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setPicked({ stage: stageId, tab: key })}
                  className={`h-10 px-3 -mb-px inline-flex items-center gap-2 border-b-2 text-ui font-medium ${tab === key ? 'border-brand-500 text-cream' : 'border-transparent text-cream/60 hover:text-cream'}`}>
                  {key === 'code' && inFix && <span className="w-1.5 h-1.5 rounded-full bg-rose-500 animate-pulse" aria-hidden="true" />}
                  {label}{key === 'code' && inFix ? ' · live' : ''}
                </button>
              ))}
            </div>
          )}
          {tab === 'code' && (
            <LiveWorkspace mirror={mirror} error={mirrorError} fix={data.session.fix} stage={fixStage} stageLog={fixLog}
              name={data.candidate_name.split(' ')[0]} now={now} live={inFix} scope={roomId} />
          )}

          {!live && !ended && (
            <div className="m-auto max-w-lg w-full px-6 py-12 text-center animate-fade-up">
              <span className="relative inline-flex w-3 h-3"><span className="absolute inset-0 rounded-full bg-signal-400 animate-ping opacity-60" /><span className="relative w-3 h-3 rounded-full bg-signal-400" /></span>
              <p className="eyebrow mt-6 text-cream/60">{status === 'CANCELLED' ? 'Cancelled' : 'Waiting for the candidate'}</p>
              <h2 className="display text-page mt-3">{data.join_window?.can_join ? `The room is open. ${data.candidate_name.split(' ')[0]} hasn't joined yet.` : opensAt && opensAt > now ? `The room opens in ${clock((opensAt - now) / 1000)}.` : 'The room is closed.'}</h2>
              <p className="mt-4 text-body leading-relaxed text-cream/60">This page updates on its own. The questions come from the approved interview kit, the same for every candidate. Want something explored? Leave a note now and the interviewer follows it up after the first answer.</p>
              <a href={`/interview/${roomId}?as=candidate`} target="_blank" rel="noreferrer" className="mt-6 inline-flex items-center gap-1.5 text-ui font-medium text-cream/60 hover:text-cream">Open the candidate's view (for testing) <ArrowRight size={12} /></a>
            </div>
          )}

          {tab === 'transcript' && (live || (ended && transcript.length > 0)) && (
            <ol ref={scrollRef} onScroll={onScroll} className={`flex-1 overflow-y-auto px-6 sm:px-10 py-6 space-y-6 min-h-[320px] ${hasCode ? 'lg:min-h-[calc(100vh-9rem)]' : ''}`} aria-live="polite">
              {transcript.map((t, i) => {
                const firstOfTurn = t.speaker === 'interviewer' && transcript.findIndex(x => x.speaker === 'interviewer' && x.turn === t.turn) === i;
                const used = firstOfTurn ? notesByTurn[t.turn] || [] : [];
                return (
                  <li key={i} className="animate-fade-in max-w-[820px]">
                    <p className={`text-caption font-medium ${t.speaker === 'candidate' ? 'text-brand-400' : 'text-signal-300'}`}>
                      {turnLabel(t, firstOfTurn, data.candidate_name.split(' ')[0], maxQ, defendN, readIds)}
                    </p>
                    <p className={`mt-1.5 text-title leading-relaxed ${t.speaker === 'candidate' ? 'text-cream/80 pl-4 border-l border-brand-500/40' : 'text-cream'}`}>{t.text}</p>
                    {t.speaker === 'candidate' && <div className="pl-4"><AnswerEvidence a={assessmentByTurn[t.turn]} /></div>}
                    {used.map(n => (
                      <p key={n.id} className="mt-2 inline-flex items-start gap-1.5 text-caption text-signal-300/90 bg-signal-500/[0.08] border border-signal-400/20 px-2.5 py-1.5">
                        <CornerDownRight size={12} className="mt-[2px] shrink-0" /> Followed {n.author_name}'s note: “{n.text}”
                      </p>
                    ))}
                  </li>
                );
              })}
              {live && (
                <li className="flex items-center gap-2.5 text-caption text-cream/60">
                  {data.session.thinking
                    ? <><Loader2 size={13} className="animate-spin text-signal-300" /> {planning ? 'Interviewer is preparing questions about their work' : inFix ? 'The coding workspace is busy (tests or a check)' : inClose ? 'Interviewer is replying' : kitMode ? 'Interviewer is deciding: follow up or move on' : `Interviewer is preparing question ${q + 1}`}{pending.length ? ` · using ${pending.length} note${pending.length > 1 ? 's' : ''}` : ''}</>
                    : <><span className="flex gap-1">{[0, 1, 2].map(k => <span key={k} className="w-1.5 h-1.5 bg-brand-400 animate-blink" style={{ animationDelay: `${k * 0.2}s` }} />)}</span> {inFix ? `${data.candidate_name.split(' ')[0]} is ${data.session.stage.type === 'build' ? 'building the feature' : 'working on the coding exercise'}` : inRead && readN ? `Waiting for ${data.candidate_name.split(' ')[0]}'s answer to ${data.session.current_kind === 'follow_up' ? 'the follow-up on ' : ''}R${Math.min((read.index || 0) + 1, readN)}, about the code` : inDefend && defendN ? `Waiting for ${data.candidate_name.split(' ')[0]}'s answer to ${data.session.current_kind === 'follow_up' ? 'the follow-up on ' : ''}${defend.probes[Math.min(defend.index || 0, defendN - 1)].id}` : inClose ? `Waiting for ${data.candidate_name.split(' ')[0]}: their questions for you (not scored)` : <>Waiting for {data.candidate_name.split(' ')[0]}'s answer to {kitMode && data.session.current_kind === 'follow_up' ? `the follow-up on question ${q}` : `question ${q}`}</>}</>}
                </li>
              )}
            </ol>
          )}

          {ended && (
            <div className="px-6 sm:px-10 py-6 border-t border-white/[0.07] flex flex-wrap items-center gap-x-8 gap-y-3">
              <div>
                <p className="eyebrow text-cream/60">Interview ended</p>
                <p className="mt-1 text-body text-cream">{status === 'CANCELLED' ? 'Cancelled by the hiring team' : END_REASON[data.end_reason] || (data.ended_by && data.ended_by !== 'candidate' && data.ended_by !== 'system' ? `Ended by the ${ROLE_LABEL[data.ended_by]?.toLowerCase() || data.ended_by}` : 'Finished')}</p>
              </div>
              <div>
                <p className="eyebrow text-cream/60">AI assessment</p>
                <p className="mt-1 text-body text-cream flex items-center gap-2">
                  {data.evaluation_status === 'complete' ? 'Ready' : data.evaluation_status === 'skipped_no_answers' ? 'No answers to assess' : data.evaluation_status === 'failed' ? 'Failed. It retries when opened' : <><Loader2 size={13} className="animate-spin" /> Evaluating</>}
                </p>
              </div>
              {status !== 'CANCELLED' && <a href={reviewHref} className="cta ml-auto"><span className="flex-1">{me?.role === 'recruiter' ? 'Back to interviews' : 'Open the review'}</span><span><ArrowRight size={16} /></span></a>}
            </div>
          )}
        </section>

        {/* ── right: notes to the interviewer ───────────────────────────── */}
        <aside className="flex flex-col min-h-0 border-t lg:border-t-0 lg:border-l border-white/[0.07] bg-ink-2/40">
          <ReportsLive roomId={roomId} ended={ended} now={now} firstName={data.candidate_name.split(' ')[0]} />
          <CoverageMeter rows={coverageRows} started={started} />
          <div className="eyebrow flex items-center justify-between px-6 h-12 border-b border-white/[0.07] text-cream/60">
            <span className="flex items-center gap-2"><MessageSquarePlus size={13} /> Guide the interviewer</span>
            <span className="normal-case font-normal tracking-normal font-sans text-caption">{pending.length} waiting</span>
          </div>

          {(inClose || (inFix && !defendAhead)) && !ended ? (
            <p className="px-6 py-5 border-b border-white/[0.07] text-ui leading-relaxed text-cream/60">
              {inFix
                ? 'The candidate is working on the coding exercise. The interviewer stays quiet until it ends, so notes aren\'t used now.'
                : 'The candidate is asking their own questions now. The interviewer answers from the job post only, and this part isn\'t scored, so notes aren\'t used.'}
            </p>
          ) : !ended ? (
            <form onSubmit={sendNote} className="px-6 pt-5 pb-4 border-b border-white/[0.07]">
              {inFix && <p className="mb-3 text-ui leading-relaxed text-cream/60">The interviewer stays quiet while they code. After the exercise it asks about their work, and notes you send now shape those questions.</p>}
              <label htmlFor="note" className="sr-only">Note for the interviewer</label>
              <textarea id="note" rows={3} maxLength={500} value={draft} onChange={e => setDraft(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) sendNote(e); }}
                placeholder={inFix ? 'e.g. Ask why they changed the discount check' : live ? 'e.g. Ask how they tested the caching change' : 'e.g. Ask about their Kafka project'}
                className="w-full resize-none bg-ink border border-white/15 focus:border-signal-400/60 px-3 py-2.5 text-ui text-cream placeholder:text-cream/60 focus:outline-none" />
              <div className="mt-2 flex flex-wrap gap-1.5">
                {(inFix ? FIX_SUGGESTIONS : [...gapSuggestions, ...SUGGESTIONS]).map(s => (
                  <button key={s} type="button" onClick={() => setDraft(s)} className="px-2 py-1 border border-white/10 hover:border-white/30 text-caption text-cream/60 hover:text-cream transition-colors">{s}</button>
                ))}
              </div>
              <div className="mt-3 flex items-center gap-3">
                <button type="submit" disabled={!draft.trim() || sending} className="h-10 px-4 bg-signal-600 hover:bg-signal-700 text-white text-ui font-medium disabled:opacity-35 inline-flex items-center gap-1.5">
                  {sending ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />} Send note
                </button>
                <span className="text-caption text-cream/60">{inFix ? 'Used in the questions about their work' : live ? 'Used in the next follow-up' : 'Used after the first answer'}</span>
              </div>
              {flash && <p className={`mt-3 text-ui ${flash.tone === 'error' ? 'text-rose-300' : 'text-emerald-300'}`}>{flash.text}</p>}
            </form>
          ) : (
            <p className="px-6 py-4 border-b border-white/[0.07] text-ui text-cream/60">The interview has ended. Notes are kept here for the record.</p>
          )}

          <ol className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
            {notes.length === 0 && <li className="text-ui text-cream/60">No notes yet. A note becomes the interviewer's next follow-up, phrased in its own words. The kit questions themselves don't change.</li>}
            {[...notes].reverse().map(n => (
              <li key={n.id} className="border border-white/[0.08] px-3.5 py-3">
                <p className="text-ui leading-relaxed text-cream">{n.text}</p>
                <div className="mt-2 flex items-center gap-2 text-caption">
                  {n.status === 'applied'
                    ? <span className="text-emerald-400">Used · turn {n.applied_turn}</span>
                    : ended ? <span className="text-cream/60">Not used</span>
                    : <span className="text-amber-300">Waiting</span>}
                  <span className="text-cream/60 normal-case font-normal tracking-normal font-sans text-caption">· {n.author_name} · {ago(n.created_at, now)}</span>
                  {n.status === 'pending' && !ended && (
                    <button type="button" onClick={() => withdraw(n.id)} className="ml-auto inline-flex items-center gap-1 text-cream/60 hover:text-rose-300"><Undo2 size={11} /> Withdraw</button>
                  )}
                </div>
              </li>
            ))}
          </ol>
        </aside>
      </div>
    </Shell>
  );
}

/* Problems the candidate reports from the room ("I can't hear the interviewer"; app/api/routes/messages.py)
   as they arrive, and the observers' answers, which the candidate sees at the top of their page. */
function ReportsLive({ roomId, ended, now, firstName }) {
  const [items, setItems] = useState([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let alive = true;
    const get = () => api(`/api/rooms/${roomId}/reports`).then(d => alive && setItems(d.items || [])).catch(() => {});
    get();
    const t = ended ? null : setInterval(() => { if (document.visibilityState === 'visible') get(); }, 10_000);
    return () => { alive = false; if (t) clearInterval(t); };
  }, [roomId, ended]);
  const reports = items.filter(i => i.by === 'sender');
  if (!reports.length) return null;
  const reply = async (e) => {
    e.preventDefault();
    if (!draft.trim() || busy) return;
    setBusy(true); setError('');
    try {
      const d = await api(`/api/rooms/${roomId}/reports/reply`, { method: 'POST', body: { text: draft.trim() } });
      setItems(d.items || []); setDraft('');
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };
  const where = (r) => r?.phase === 'lobby' ? 'From the lobby' : r?.phase === 'ended' ? 'After the interview' : r?.turn ? `Turn ${r.turn}` : 'During the interview';
  return (
    <section className="border-b border-white/[0.07] bg-rose-500/[0.07]" aria-label={`Reported by ${firstName}`}>
      <div className="eyebrow flex items-center justify-between px-6 h-12 border-b border-white/[0.07] text-rose-300">
        <span className="flex items-center gap-2"><AlertTriangle size={13} /> Reported by {firstName}</span>
        <span className="count bg-white/10 text-cream">{reports.length}</span>
      </div>
      <ol className="px-6 py-4 space-y-3 max-h-60 overflow-y-auto" aria-live="polite">
        {items.map(i => (
          <li key={i.id} className={i.by === 'team' ? 'pl-3 border-l border-signal-400/50' : ''}>
            <p className="text-caption text-cream/60">{i.by === 'team' ? `Reply from ${i.name}` : where(i.report)} · {ago(i.at, now)}</p>
            {i.label && <p className="mt-0.5 text-ui font-medium text-cream">{i.label}</p>}
            {i.text && <p className="mt-0.5 text-ui leading-relaxed text-cream/80 whitespace-pre-wrap break-words">{i.text}</p>}
          </li>
        ))}
      </ol>
      {!ended && (
        <form onSubmit={reply} className="px-6 pb-4">
          <label htmlFor="report-reply" className="sr-only">Reply to {firstName}</label>
          <div className="flex gap-2">
            <input id="report-reply" value={draft} maxLength={4000} onChange={e => setDraft(e.target.value)} placeholder={`Reply to ${firstName}`}
              className="flex-1 min-w-0 h-9 bg-ink border border-white/15 focus:border-signal-400/60 px-3 text-ui text-cream placeholder:text-cream/60 focus:outline-none" />
            <button type="submit" disabled={!draft.trim() || busy} className="h-9 px-3 bg-cream text-ink text-caption font-medium hover:bg-white disabled:cursor-not-allowed disabled:bg-white/20 disabled:text-cream/60 inline-flex items-center gap-1.5">
              {busy ? <Loader2 size={12} className="animate-spin" /> : <Send size={12} />} Reply
            </button>
          </div>
          <p className="mt-1.5 text-caption text-cream/60">{firstName} sees your reply at the top of their screen. For example: “You can type your answers instead.”</p>
          {error && <p className="mt-1.5 text-ui text-rose-300">{error}</p>}
        </form>
      )}
    </section>
  );
}

function Shell({ roomId, title, right, children }) {
  return (
    <div className="relative min-h-screen bg-ink text-cream flex flex-col overflow-hidden grain">
      <div className="absolute inset-0 bg-grid-ink pointer-events-none" />
      <header className="relative z-10 flex items-center justify-between gap-3 px-4 sm:px-8 h-16 border-b border-white/[0.07]">
        <div className="flex items-center gap-3 min-w-0">
          <BrandMark size={26} />
          <span className="font-display text-title font-medium">TalentOps</span>
          <span className="hidden sm:inline text-caption text-cream/60 truncate">/ Observer{title ? ` / ${title}` : ''}</span>
        </div>
        {right || <span className="text-caption text-cream/60">Room · {roomId.slice(0, 8)}</span>}
      </header>
      <main className="relative z-10 flex-1 flex flex-col min-h-0">{children}</main>
    </div>
  );
}

function StatusPill({ status, thinking }) {
  const map = {
    ACTIVE: { label: thinking ? 'Live · thinking' : 'Live', dot: 'bg-rose-500', text: 'text-rose-300', ping: true },
    SCHEDULED: { label: 'Not started', dot: 'bg-cream/40', text: 'text-cream/60' },
    WAITING: { label: 'Waiting', dot: 'bg-amber-400', text: 'text-amber-300' },
    CANCELLED: { label: 'Cancelled', dot: 'bg-cream/30', text: 'text-cream/60' },
  };
  const s = map[status] || { label: 'Ended', dot: 'bg-emerald-400', text: 'text-emerald-300' };
  return (
    <span className={`eyebrow inline-flex items-center gap-2 ${s.text}`}>
      <span className="relative inline-flex w-2 h-2">
        {s.ping && <span className={`absolute inset-0 rounded-full ${s.dot} animate-ping opacity-70`} />}
        <span className={`relative w-2 h-2 rounded-full ${s.dot}`} />
      </span>
      {s.label}
    </span>
  );
}
