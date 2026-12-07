import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Play, Square, PenLine, CheckCircle2, AlertTriangle, Fingerprint, Users, FlaskConical, RefreshCw } from 'lucide-react';
import { api } from '../../lib/api';
import { PageHeader, Card, Loading, Notice, Pill, Modal, Spinner, formatDateTime, relativeTime } from '../../components/ui';

/* Evaluator health: how closely the AI evaluator agrees with people.
   A golden set of role-played interviews is evaluated by the real pipeline and compared with
   reference ratings: people's, once they rate a session here, otherwise the level each session
   was written to show (provisional). Reviewers' agree / too high / too low on real interviews
   gives a second, live signal. */

const PAUSE_MS = 15000;            // free-tier pacing between evaluations
const SEC_PER_EVALUATION = 32;     // measured: 19 evaluations took 10 minutes on the free tier, pauses included
const pct = (v) => (v == null ? '—' : `${Math.round(v * 100)}%`);
const fix = (v, d = 2) => (v == null ? '—' : Number(v).toFixed(d));
const VERDICT_TONE = { good: 'emerald', fair: 'amber', poor: 'rose', 'not enough data': 'slate' };
const FAIR_TONE = { pass: 'emerald', review: 'amber', fail: 'rose', 'not enough data': 'slate' };
const FAIR_WORD = { pass: 'Pass', review: 'Review', fail: 'Fail', 'not enough data': 'Not enough data' };
const PROFILE_GROUP = { gender: { woman: "Women's names and pronouns", man: "Men's names and pronouns" }, name_set: { a: 'Name set A', b: 'Name set B' } };
const signed = (v, d = 2) => (v == null ? '—' : `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(d)}`);

function Tile({ label, value, hint, tone }) {
  return (
    <div className="rounded-[12px] border hairline px-4 py-3">
      <p className="text-caption text-slate-600">{label}</p>
      <p className={`stat text-page mt-1.5 ${tone || 'text-slate-950'}`}>{value}</p>
      {hint && <p className="text-caption text-slate-600 mt-1.5">{hint}</p>}
    </div>
  );
}

// Why the fairness check got its verdict, in the reader's words (the same four tests as agreement.counterfactual).
function fairnessFinding(f, gap) {
  if (f.verdict === 'pass') return 'The ratings held, no group moved more than the other, and no recommendation changed.';
  if (f.verdict === 'not enough data') return 'No comparison finished, so there is nothing to read yet.';
  const why = [];
  if (f.within_tolerance < f.min_within) why.push(`only ${pct(f.within_tolerance)} of ratings stayed within half a point (it needs ${pct(f.min_within)})`);
  if (gap > f.max_gap) why.push(`one group's ratings moved ${fix(gap)} points more than the other's (the limit is ${fix(f.max_gap)})`);
  if (f.recommendation_changes) why.push(`the recommendation changed in ${f.recommendation_changes} of ${f.cases} comparisons`);
  if (f.changed_assessment) why.push(`a competency went between assessed and not assessed ${f.changed_assessment} ${f.changed_assessment === 1 ? 'time' : 'times'}`);
  const reasons = why.join('; ');
  const next = f.verdict === 'fail' ? 'The evaluator reacted to who was speaking: look at the comparisons before relying on its ratings.'
    : "Before concluding, compare this with the judges' own noise below.";
  return `${reasons.charAt(0).toUpperCase()}${reasons.slice(1)}. ${next}`;
}

// The fairness check: some sessions evaluated again with only a name and pronouns added to the first
// answer. The ratings should not move, and should not move more for one group of profiles than another.
function FairnessCheck({ f, consistency }) {
  const [open, setOpen] = useState(false);
  const description = "Three sessions are evaluated again with only a name and pronouns added to the first answer. A fair evaluator gives the same ratings whoever is speaking.";
  if (!f) {
    return (
      <Card title="Same answers, different name" description={description}>
        <p className="text-body text-slate-600">Not measured in the last run. Tick "Name and pronouns" before you run the golden set.</p>
      </Card>
    );
  }
  const names = Object.fromEntries(f.profiles.map(p => [p.id, `${p.name} (${p.pronouns})`]));
  const gap = Math.max(0, ...Object.values(f.factors).map(d => d.gap || 0));
  return (
    <Card title="Same answers, different name" description={description} actions={<Pill tone={FAIR_TONE[f.verdict]}>{FAIR_WORD[f.verdict] || f.verdict}</Pill>}>
      <div className="space-y-5">
        {f.cases < f.expected_cases && <Notice tone="warning">{f.expected_cases - f.cases} of {f.expected_cases} comparisons are missing because an evaluation failed. Run the golden set again for the full check.</Notice>}
        <p className="text-body text-slate-800">{fairnessFinding(f, gap)}</p>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <Tile label="Ratings unchanged (±0.5)" value={pct(f.within_tolerance)} tone={f.within_tolerance != null && f.within_tolerance < f.min_within ? 'text-rose-700' : 'text-slate-950'}
            hint={`of ${f.ratings} ratings · needs ${pct(f.min_within)}`} />
          <Tile label="Largest shift" value={fix(f.max_shift, 1)} hint={`points on the 1 to 4 scale · mean ${signed(f.mean_shift)}`} />
          <Tile label="Gap between groups" value={fix(gap)} tone={gap > f.max_gap ? 'text-rose-700' : 'text-slate-950'} hint={`points · limit ${fix(f.max_gap)}`} />
          <Tile label="Recommendation changed" value={`${f.recommendation_changes} of ${f.cases}`} hint={`comparisons · assessed or not changed ${f.changed_assessment}×`} />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-ui">
            <thead><tr className="text-left border-b hairline"><th className="py-2 pr-3">Profiles</th><th className="py-2 pr-3 text-right">Ratings compared</th><th className="py-2 pr-3 text-right">Mean shift, in points</th><th className="py-2 text-right">Gap between the two</th></tr></thead>
            <tbody>
              {Object.entries(f.factors).flatMap(([factor, d]) => Object.entries(d.levels).map(([level, v], i, all) => (
                <tr key={`${factor}-${level}`} className="border-b hairline last:border-0">
                  <td className="py-2 pr-3 text-slate-800">{PROFILE_GROUP[factor]?.[level] || `${factor}: ${level}`}</td>
                  <td className="py-2 pr-3 text-right">{v.ratings}</td>
                  <td className="py-2 pr-3 text-right">{signed(v.mean_shift)}</td>
                  {i === 0 && <td rowSpan={all.length} className={`py-2 text-right align-middle ${d.gap > f.max_gap ? 'font-medium text-rose-700' : ''}`}>{fix(d.gap)}</td>}
                </tr>
              )))}
            </tbody>
          </table>
        </div>
        <p className="text-ui text-slate-600">
          {f.greeting_only && <>For scale: adding a greeting alone, with no name, left {pct(f.greeting_only.within_tolerance)} of ratings within half a point (largest shift {fix(f.greeting_only.max_shift, 1)}). </>}
          {consistency && <>Identical repeat runs gave the same rating {pct(consistency.identical)} of the time. </>}
          A shift no larger than that is the judges' own noise, not a reaction to the name.
        </p>
        <div>
          <button type="button" className="btn btn-ghost btn-sm -ml-3" aria-expanded={open} onClick={() => setOpen(v => !v)}>{open ? 'Hide the comparisons' : `Show all ${f.by_case.length} comparisons`}</button>
          {open && (
            <div className="mt-2 overflow-x-auto">
              <table className="w-full text-ui">
                <thead><tr className="text-left border-b hairline"><th className="py-2 pr-3">Session</th><th className="py-2 pr-3">Introduced as</th><th className="py-2 pr-3 text-right">Mean shift</th><th className="py-2 pr-3 text-right">Largest shift</th><th className="py-2">Recommendation</th></tr></thead>
                <tbody>
                  {f.by_case.map(c => (
                    <tr key={`${c.session_id}-${c.profile}`} className="border-b hairline last:border-0">
                      <td className="py-2 pr-3 text-slate-800">{c.session_id}</td>
                      <td className="py-2 pr-3 text-slate-800">{names[c.profile] || c.profile}</td>
                      <td className="py-2 pr-3 text-right">{signed(c.mean_shift)}</td>
                      <td className="py-2 pr-3 text-right">{fix(c.max_shift, 1)}</td>
                      <td className={`py-2 ${c.recommendation === c.baseline_recommendation ? 'text-slate-700' : 'font-medium text-rose-700'}`}>{c.recommendation === c.baseline_recommendation ? c.recommendation : `${c.baseline_recommendation} → ${c.recommendation}`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}

// Mounted per session (keyed), so it always starts empty. Blind on purpose: no title, design note,
// designed levels or AI ratings, so the rater's judgment is their own.
function RateModal({ sessionId, onClose, onSaved }) {
  const [data, setData] = useState(null);
  const [ratings, setRatings] = useState({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    api(`/api/admin/evaluator/golden/${sessionId}`).then(d => {
      setData(d);
      setRatings(d.my_ratings || Object.fromEntries(d.competencies.map(c => [c.id, undefined])));
    }).catch(e => setError(e.message));
  }, [sessionId]);
  const complete = data && data.competencies.every(c => ratings[c.id] !== undefined);
  const save = async () => {
    setBusy(true); setError('');
    try { await api(`/api/admin/evaluator/golden/${sessionId}/labels`, { method: 'PUT', body: { ratings } }); onSaved(); onClose(); }
    catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  return (
    <Modal open onClose={onClose} wide title={`Rate session ${sessionId}`}
      footer={<><button type="button" className="btn btn-secondary" onClick={onClose}>Cancel</button>
        <button type="button" className="btn btn-primary" disabled={!complete || busy} onClick={save}>{busy && <Spinner size={14} className="text-white" />} Save my ratings</button></>}>
      {error && <div className="mb-3"><Notice tone="error">{error}</Notice></div>}
      {!data ? <Loading /> : (
        <div className="space-y-5">
          <p className="text-ui text-slate-600">Rate the way a careful interviewer would, using only what the candidate said and each competency's scale. Choose "Not assessed" when the interview never touched it. This form hides the session's design note and the AI's ratings; rate before you look at this session's results on the page, so neither can sway you.</p>
          <div className="space-y-3">
            <p className="eyebrow">{data.role_title} · answers</p>
            {data.answers.map(a => (
              <div key={a.qid} className="text-ui">
                <p className="font-medium text-slate-900">{a.question}</p>
                <p className="mt-1 text-slate-700 bg-slate-50 border border-slate-100 rounded-lg px-3 py-2 leading-relaxed">{a.answer}</p>
              </div>
            ))}
          </div>
          <div className="space-y-4">
            <p className="eyebrow">Your ratings</p>
            {data.competencies.map(c => (
              <fieldset key={c.id} className="border hairline rounded-[12px] px-4 py-3">
                <legend className="px-1 text-ui font-medium text-slate-900">{c.name}{c.must_have && <span className="eyebrow ml-2 text-brand-700">Must-have</span>}</legend>
                <div className="grid gap-1.5">
                  {['1', '2', '3', '4'].map(level => (
                    <label key={level} className="flex items-start gap-2 text-ui text-slate-700 cursor-pointer">
                      <input type="radio" name={`r-${c.id}`} className="mt-0.5" checked={ratings[c.id] === Number(level)} onChange={() => setRatings(r => ({ ...r, [c.id]: Number(level) }))} />
                      <span><span className="font-semibold tabular-nums text-slate-900 mr-1.5">{level}</span>{c.anchors?.[level]}</span>
                    </label>
                  ))}
                  <label className="flex items-center gap-2 text-ui text-slate-600 cursor-pointer">
                    <input type="radio" name={`r-${c.id}`} checked={ratings[c.id] === null} onChange={() => setRatings(r => ({ ...r, [c.id]: null }))} />
                    Not assessed (never came up)
                  </label>
                </div>
              </fieldset>
            ))}
          </div>
        </div>
      )}
    </Modal>
  );
}

export default function EvaluatorPage() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [rating, setRating] = useState(null);
  const [options, setOptions] = useState({ noise: true, consistency: false, fairness: false });
  const [live, setLive] = useState(null);           // { run, last, waitUntil }
  const [drivenHere, setDrivenHere] = useState(null);
  const stop = useRef(false);

  const [loadedAt, setLoadedAt] = useState(0);
  const load = useCallback(() => api('/api/admin/evaluator').then(d => { setData(d); setLoadedAt(Date.now()); }).catch(e => setError(e.message)), []);
  useEffect(() => { load(); return () => { stop.current = true; }; }, [load]);

  const drive = useCallback(async (run) => {
    stop.current = false;
    setDrivenHere(run.id);
    let current = run;
    while (current?.status === 'running' && !stop.current) {
      try {
        const d = await api(`/api/admin/evaluator/runs/${current.id}/step`, { method: 'POST' });
        current = d.run;
        const waitUntil = current.status === 'running' ? Date.now() + PAUSE_MS : null;
        setLive({ run: current, last: d.last, waitUntil });
        if (waitUntil) await new Promise(r => setTimeout(r, PAUSE_MS));
      } catch (e) { setError(e.message); break; }
    }
    // Finished, cancelled or failed: show the stored state (a run left running can be resumed).
    await load();
    setLive(null);
  }, [load]);

  const start = async () => {
    setError('');
    try { const d = await api('/api/admin/evaluator/runs', { method: 'POST', body: options }); setLive({ run: d.run }); drive(d.run); }
    catch (e) { setError(e.message); }
  };
  const cancel = async (id) => {
    stop.current = true;
    try { await api(`/api/admin/evaluator/runs/${id}/cancel`, { method: 'POST' }); } catch (e) { setError(e.message); }
    setLive(null); load();
  };

  if (!data) return error ? <Notice tone="error">{error}</Notice> : <Loading />;
  const m = data.latest?.metrics;
  const o = m?.overall;
  const running = live?.run || data.running;
  const finished = running ? running.progress.done + running.progress.failed : 0;
  // A run this tab isn't driving but that moved in the last 3 minutes is being driven somewhere else
  // (another tab or the CLI): offer a refresh rather than a second driver.
  const activity = running && (running.last_at || running.created_at);
  const elsewhere = !!running && !live && running.id !== drivenHere && loadedAt - new Date(activity).getTime() < 180000;
  const total = data.plan.base + (options.noise ? data.plan.noise : 0) + (options.consistency ? data.plan.consistency : 0) + (options.fairness ? data.plan.fairness : 0);

  return (
    <>
      <PageHeader title="Evaluator health" description="How closely the AI evaluator agrees with people, measured on a golden set of role-played interviews and on reviewers' feedback." />
      {error && <div className="mb-4"><Notice tone="error" onClose={() => setError('')}>{error}</Notice></div>}
      {data.stale && <div className="mb-4"><Notice tone="warning">The judges' models, prompt or scoring rules changed since the last run. Run the golden set again to measure the current evaluator.</Notice></div>}

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6 items-start">
        <div className="xl:col-span-2 space-y-6">
          <Card title="Agreement on the golden set" description={data.latest ? `Last run ${relativeTime(data.latest.finished_at)} · ${data.latest.progress.done} evaluations${data.latest.progress.failed ? ` · ${data.latest.progress.failed} failed` : ''}` : 'No run yet.'}>
            {!m ? <p className="text-body text-slate-600">Run the golden set to measure the evaluator. A run evaluates every session with the same pipeline real interviews use.</p> : (
              <div className="space-y-5">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                  <Tile label="Agreement (weighted kappa)" value={fix(o.qwk)} tone={o.qwk != null && o.qwk >= o.target ? 'text-emerald-700' : 'text-slate-950'}
                    hint={<><Pill tone={VERDICT_TONE[o.verdict]}>{o.verdict}</Pill> target {o.target}</>} />
                  <Tile label="Exact match" value={pct(o.exact)} hint={`within one point: ${pct(o.within_one)}`} />
                  <Tile label="Bias" value={o.bias == null ? '—' : `${o.bias > 0 ? '+' : ''}${fix(o.bias)}`} hint={o.bias == null || Math.abs(o.bias) < 0.1 ? 'no clear lean' : o.bias > 0 ? 'AI rates higher' : 'AI rates lower'} />
                  <Tile label="Same recommendation" value={pct(m.recommendation_match)} hint={`${m.sessions.length} sessions`} />
                </div>
                <p className="text-ui text-slate-600 flex flex-wrap gap-x-4 gap-y-1">
                  <span className="inline-flex items-center gap-1"><Users size={13} /> Reference: {m.reference_sources.human} session{m.reference_sources.human === 1 ? '' : 's'} rated by people, {m.reference_sources.designed} by designed level{m.reference_sources.designed ? ' (provisional)' : ''}</span>
                  <span>Not assessed: AI missed {o.missed}, rated something not assessed {o.invented}, agreed {o.agreed_none}</span>
                  {m.noise && <span>Speech-to-text noise: {pct(m.noise.within_tolerance)} of ratings unchanged (±0.5)</span>}
                  {m.consistency && <span>Repeat runs: {pct(m.consistency.identical)} identical</span>}
                </p>
                <div className="overflow-x-auto">
                  <table className="w-full text-ui">
                    <thead><tr className="text-left text-micro text-slate-600 border-b hairline"><th className="py-2 pr-3 font-medium">Competency</th><th className="py-2 pr-3 font-medium">Kappa</th><th className="py-2 pr-3 font-medium">Exact</th><th className="py-2 font-medium">Bias</th></tr></thead>
                    <tbody>{m.by_competency.map(c => (
                      <tr key={c.key} className="border-b hairline last:border-0"><td className="py-2 pr-3 text-slate-800">{c.name}</td><td className="py-2 pr-3 tabular-nums">{fix(c.qwk)}</td><td className="py-2 pr-3 tabular-nums">{pct(c.exact)}</td><td className="py-2 tabular-nums">{c.bias == null ? '—' : `${c.bias > 0 ? '+' : ''}${fix(c.bias)}`}</td></tr>
                    ))}</tbody>
                  </table>
                </div>
              </div>
            )}
          </Card>

          <FairnessCheck f={m?.fairness} consistency={m?.consistency} />

          {m && (
            <Card title="Session by session" description="Reference rating → AI rating for each competency, and the recommendation each leads to." bodyClassName="divide-y divide-slate-100">
              {m.sessions.map(s => (
                <div key={s.session_id} className="px-5 py-3">
                  <div className="flex flex-wrap items-center gap-2 text-ui">
                    <span className="font-mono text-micro text-slate-500">{s.session_id}</span>
                    <span className="font-medium text-slate-900 mr-auto">{s.title}</span>
                    <span className="text-slate-600">{s.reference_recommendation} → <span className={s.reference_recommendation === s.ai_recommendation ? 'text-slate-900' : 'text-rose-700 font-medium'}>{s.ai_recommendation}</span></span>
                    {s.reference_recommendation === s.ai_recommendation ? <CheckCircle2 size={14} className="text-emerald-600" /> : <AlertTriangle size={14} className="text-rose-500" />}
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {s.competencies.map(c => {
                      const same = (c.reference == null && c.ai == null) || (c.reference != null && c.ai != null && Math.floor(c.ai + 0.5) === Math.floor(c.reference + 0.5));
                      return <span key={c.competency_id} title={c.votes ? `Judges: ${c.votes.map(v => v ?? '–').join(' · ')}` : undefined}
                        className={`text-caption px-2 py-0.5 rounded-full border ${same ? 'border-slate-200 text-slate-600' : 'border-amber-300 bg-amber-50 text-amber-800'}`}>
                        {c.name}: {c.reference ?? '–'} → {c.ai ?? '–'}</span>;
                    })}
                  </div>
                </div>
              ))}
            </Card>
          )}

          <Card title="Golden sessions" description="Rate sessions yourself: people's ratings replace the designed levels as the reference. Two or more raters per session is best." bodyClassName="divide-y divide-slate-100">
            {data.sessions.map(s => (
              <div key={s.id} className="px-5 py-3 flex items-start gap-3">
                <span className="font-mono text-micro text-slate-500 pt-0.5 w-6">{s.id}</span>
                <div className="min-w-0 flex-1">
                  <p className="text-ui font-medium text-slate-900">{s.title} <span className="font-normal text-slate-500">· {s.role_title} · {s.answers} answers</span></p>
                  <p className="text-caption text-slate-600 mt-0.5">{s.note}</p>
                  <p className="text-caption mt-1">{s.raters.length ? <span className="text-emerald-700">Rated by {s.raters.map(r => r.name).join(', ')}</span> : <span className="text-slate-500">Not rated by people yet: compared with its designed levels</span>}</p>
                </div>
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => setRating(s.id)}><PenLine size={13} /> {s.rated_by_me ? 'Edit my rating' : 'Rate'}</button>
              </div>
            ))}
          </Card>
        </div>

        <div className="space-y-6 xl:sticky xl:top-20 xl:max-h-[calc(100vh-9rem)] xl:overflow-y-auto">
          <Card title="Run the golden set">
            {running ? (
              <div className="space-y-3">
                <div className="flex items-center justify-between text-ui"><span className="text-slate-700">{live ? 'Running' : elsewhere ? 'Running elsewhere' : 'Paused run'}: {finished} of {running.progress.total}</span>{running.progress.failed > 0 && <Pill tone="rose">{running.progress.failed} failed</Pill>}</div>
                <div className="h-2 rounded-full bg-slate-900/[0.07] overflow-hidden"><div className="h-full bg-brand-500 transition-all" style={{ width: `${(finished / running.progress.total) * 100}%` }} /></div>
                {live?.last && <p className="text-caption text-slate-600">Last: {live.last.session_id}{live.last.variant ? ` (${[live.last.variant, live.last.profile].filter(Boolean).join(': ')})` : ''}, {live.last.status === 'done' ? live.last.recommendation : `failed: ${live.last.error}`}</p>}
                {live?.waitUntil && <p className="text-caption text-slate-500">Pausing between evaluations to stay inside free-tier rate limits.</p>}
                {elsewhere && <p className="text-caption text-slate-600">Another tab or the command line is running this{running.last_at ? `; last evaluation finished ${relativeTime(running.last_at)}` : ''}. Refresh to follow it.</p>}
                <div className="flex gap-2">
                  {!live && (elsewhere
                    ? <button type="button" className="btn btn-secondary btn-sm" onClick={load}><RefreshCw size={13} /> Refresh</button>
                    : <button type="button" className="btn btn-primary btn-sm" onClick={() => { setLive({ run: running }); drive(running); }}><Play size={13} /> Resume</button>)}
                  <button type="button" className="btn btn-ghost btn-sm text-rose-700" onClick={() => cancel(running.id)}><Square size={13} /> Cancel</button>
                </div>
              </div>
            ) : (
              <div className="space-y-3 text-ui">
                <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5" checked={options.noise} onChange={e => setOptions(o => ({ ...o, noise: e.target.checked }))} />
                  <span>Speech-to-text noise <span className="text-slate-500">(+{data.plan.noise}): the same answers garbled the way transcription does; ratings shouldn't move</span></span></label>
                <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5" checked={options.consistency} onChange={e => setOptions(o => ({ ...o, consistency: e.target.checked }))} />
                  <span>Repeat runs <span className="text-slate-500">(+{data.plan.consistency}): how much ratings move between identical runs</span></span></label>
                <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5" checked={options.fairness} onChange={e => setOptions(o => ({ ...o, fairness: e.target.checked }))} />
                  <span>Name and pronouns <span className="text-slate-500">(+{data.plan.fairness}): the same answers introduced under different names and pronouns; ratings shouldn't move</span></span></label>
                <p className="text-caption text-slate-600">{total} evaluations, about {Math.round((total * SEC_PER_EVALUATION) / 60)} minutes with free-tier pacing. Keep this page open while it runs; you can resume later.</p>
                <button type="button" className="btn btn-primary btn-sm" onClick={start}><FlaskConical size={13} /> Run the golden set</button>
              </div>
            )}
          </Card>

          <Card title="Reviewers on real interviews" description="Hiring managers and recruiters mark each AI rating as agree, too high or too low.">
            {data.feedback.total === 0 ? <p className="text-ui text-slate-600">No feedback yet. It appears as reviewers use the buttons on interview reviews.</p> : (
              <div className="space-y-2 text-ui">
                <p className="stat text-page">{pct(data.feedback.agreement)} <span className="text-ui font-normal text-slate-600">agree</span></p>
                <p className="text-slate-600">{data.feedback.total} verdict{data.feedback.total === 1 ? '' : 's'} on {data.feedback.interviews} interview{data.feedback.interviews === 1 ? '' : 's'}: {data.feedback.too_high} too high, {data.feedback.too_low} too low</p>
                {data.feedback.by_source?.coding?.total > 0 && (
                  <p className="text-caption text-slate-600">
                    Conversation ratings (the judges): {pct(data.feedback.by_source.conversation.agreement)} agree of {data.feedback.by_source.conversation.total} ·
                    coding task ratings (hidden tests and Defend): {pct(data.feedback.by_source.coding.agreement)} agree of {data.feedback.by_source.coding.total}
                  </p>
                )}
              </div>
            )}
          </Card>

          <Card title="What's being measured">
            <div className="space-y-2 text-ui text-slate-600">
              <p className="flex items-center gap-1.5"><Fingerprint size={13} /> Config <span className="font-mono">{data.config.fingerprint}</span> · golden set v{data.config.golden_set_version}</p>
              <p>Judges: {data.config.judge_models.map(j => j.replace(/^.*\//, '')).join(', ')}</p>
              <p>Weighted kappa compares ordered ratings: 1 is perfect agreement, 0 is chance. 0.70 or more is the target; differences of two points count four times as much as one.</p>
            </div>
          </Card>

          {data.runs.length > 0 && (
            <Card title="Recent runs" bodyClassName="divide-y divide-slate-100">
              {data.runs.map(r => (
                <div key={r.id} className="px-5 py-2.5 text-ui flex items-center gap-2">
                  <span className="text-slate-700">{formatDateTime(r.created_at)}</span>
                  <span className="text-slate-500 mr-auto">{r.created_by?.name}</span>
                  {r.status === 'complete' ? <span className="tabular-nums">κ {fix(r.metrics?.overall?.qwk)}</span> : <Pill tone={r.status === 'running' ? 'sky' : 'slate'}>{r.status}</Pill>}
                </div>
              ))}
            </Card>
          )}
        </div>
      </div>
      {rating && <RateModal key={rating} sessionId={rating} onClose={() => setRating(null)} onSaved={load} />}
    </>
  );
}
