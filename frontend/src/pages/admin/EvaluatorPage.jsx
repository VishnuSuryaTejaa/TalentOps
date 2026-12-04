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

function Tile({ label, value, hint, tone }) {
  return (
    <div className="rounded-[12px] border hairline px-4 py-3">
      <p className="text-[11.5px] text-slate-500">{label}</p>
      <p className={`display text-[28px] leading-none mt-1.5 tabular-nums ${tone || 'text-slate-950'}`}>{value}</p>
      {hint && <p className="text-[11.5px] text-slate-500 mt-1.5">{hint}</p>}
    </div>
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
          <p className="text-[13px] text-slate-600">Rate the way a careful interviewer would, using only what the candidate said and each competency's scale. Choose "Not assessed" when the interview never touched it. This form hides the session's design note and the AI's ratings; rate before you look at this session's results on the page, so neither can sway you.</p>
          <div className="space-y-3">
            <p className="eyebrow">{data.role_title} · answers</p>
            {data.answers.map(a => (
              <div key={a.qid} className="text-[13px]">
                <p className="font-medium text-slate-900">{a.question}</p>
                <p className="mt-1 text-slate-700 bg-slate-50 border border-slate-100 rounded-lg px-3 py-2 leading-relaxed">{a.answer}</p>
              </div>
            ))}
          </div>
          <div className="space-y-4">
            <p className="eyebrow">Your ratings</p>
            {data.competencies.map(c => (
              <fieldset key={c.id} className="border hairline rounded-[12px] px-4 py-3">
                <legend className="px-1 text-[13px] font-medium text-slate-900">{c.name}{c.must_have && <span className="ml-2 font-mono text-[9.5px] uppercase tracking-[0.1em] text-brand-700">Must-have</span>}</legend>
                <div className="grid gap-1.5">
                  {['1', '2', '3', '4'].map(level => (
                    <label key={level} className="flex items-start gap-2 text-[12.5px] text-slate-700 cursor-pointer">
                      <input type="radio" name={`r-${c.id}`} className="mt-0.5" checked={ratings[c.id] === Number(level)} onChange={() => setRatings(r => ({ ...r, [c.id]: Number(level) }))} />
                      <span><span className="font-mono text-slate-900 mr-1.5">{level}</span>{c.anchors?.[level]}</span>
                    </label>
                  ))}
                  <label className="flex items-center gap-2 text-[12.5px] text-slate-500 cursor-pointer">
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
  const [options, setOptions] = useState({ noise: true, consistency: false });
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
  const total = data.plan.base + (options.noise ? data.plan.noise : 0) + (options.consistency ? data.plan.consistency : 0);

  return (
    <>
      <PageHeader title="Evaluator health" description="How closely the AI evaluator agrees with people, measured on a golden set of role-played interviews and on reviewers' feedback." />
      {error && <div className="mb-4"><Notice tone="error" onClose={() => setError('')}>{error}</Notice></div>}
      {data.stale && <div className="mb-4"><Notice tone="warning">The judges' models, prompt or scoring rules changed since the last run. Run the golden set again to measure the current evaluator.</Notice></div>}

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6 items-start">
        <div className="xl:col-span-2 space-y-6">
          <Card title="Agreement on the golden set" description={data.latest ? `Last run ${relativeTime(data.latest.finished_at)} · ${data.latest.progress.done} evaluations${data.latest.progress.failed ? ` · ${data.latest.progress.failed} failed` : ''}` : 'No run yet.'}>
            {!m ? <p className="text-sm text-slate-500">Run the golden set to measure the evaluator. A run evaluates every session with the same pipeline real interviews use.</p> : (
              <div className="space-y-5">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                  <Tile label="Agreement (weighted kappa)" value={fix(o.qwk)} tone={o.qwk != null && o.qwk >= o.target ? 'text-emerald-700' : 'text-slate-950'}
                    hint={<><Pill tone={VERDICT_TONE[o.verdict]}>{o.verdict}</Pill> target {o.target}</>} />
                  <Tile label="Exact match" value={pct(o.exact)} hint={`within one point: ${pct(o.within_one)}`} />
                  <Tile label="Bias" value={o.bias == null ? '—' : `${o.bias > 0 ? '+' : ''}${fix(o.bias)}`} hint={o.bias == null || Math.abs(o.bias) < 0.1 ? 'no clear lean' : o.bias > 0 ? 'AI rates higher' : 'AI rates lower'} />
                  <Tile label="Same recommendation" value={pct(m.recommendation_match)} hint={`${m.sessions.length} sessions`} />
                </div>
                <p className="text-[12.5px] text-slate-600 flex flex-wrap gap-x-4 gap-y-1">
                  <span className="inline-flex items-center gap-1"><Users size={13} /> Reference: {m.reference_sources.human} session{m.reference_sources.human === 1 ? '' : 's'} rated by people, {m.reference_sources.designed} by designed level{m.reference_sources.designed ? ' (provisional)' : ''}</span>
                  <span>Not assessed: AI missed {o.missed}, rated something not assessed {o.invented}, agreed {o.agreed_none}</span>
                  {m.noise && <span>Speech-to-text noise: {pct(m.noise.within_tolerance)} of ratings unchanged (±0.5)</span>}
                  {m.consistency && <span>Repeat runs: {pct(m.consistency.identical)} identical</span>}
                </p>
                <div className="overflow-x-auto">
                  <table className="w-full text-[13px]">
                    <thead><tr className="text-left text-[11px] text-slate-500 border-b hairline"><th className="py-2 pr-3 font-medium">Competency</th><th className="py-2 pr-3 font-medium">Kappa</th><th className="py-2 pr-3 font-medium">Exact</th><th className="py-2 font-medium">Bias</th></tr></thead>
                    <tbody>{m.by_competency.map(c => (
                      <tr key={c.key} className="border-b hairline last:border-0"><td className="py-2 pr-3 text-slate-800">{c.name}</td><td className="py-2 pr-3 tabular-nums">{fix(c.qwk)}</td><td className="py-2 pr-3 tabular-nums">{pct(c.exact)}</td><td className="py-2 tabular-nums">{c.bias == null ? '—' : `${c.bias > 0 ? '+' : ''}${fix(c.bias)}`}</td></tr>
                    ))}</tbody>
                  </table>
                </div>
              </div>
            )}
          </Card>

          {m && (
            <Card title="Session by session" description="Reference rating → AI rating for each competency, and the recommendation each leads to." bodyClassName="divide-y divide-slate-100">
              {m.sessions.map(s => (
                <div key={s.session_id} className="px-5 py-3">
                  <div className="flex flex-wrap items-center gap-2 text-[13px]">
                    <span className="font-mono text-[11px] text-slate-400">{s.session_id}</span>
                    <span className="font-medium text-slate-900 mr-auto">{s.title}</span>
                    <span className="text-slate-500">{s.reference_recommendation} → <span className={s.reference_recommendation === s.ai_recommendation ? 'text-slate-900' : 'text-rose-700 font-medium'}>{s.ai_recommendation}</span></span>
                    {s.reference_recommendation === s.ai_recommendation ? <CheckCircle2 size={14} className="text-emerald-600" /> : <AlertTriangle size={14} className="text-rose-500" />}
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {s.competencies.map(c => {
                      const same = (c.reference == null && c.ai == null) || (c.reference != null && c.ai != null && Math.floor(c.ai + 0.5) === Math.floor(c.reference + 0.5));
                      return <span key={c.competency_id} title={c.votes ? `Judges: ${c.votes.map(v => v ?? '–').join(' · ')}` : undefined}
                        className={`text-[11.5px] px-2 py-0.5 rounded-full border ${same ? 'border-slate-200 text-slate-600' : 'border-amber-300 bg-amber-50 text-amber-800'}`}>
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
                <span className="font-mono text-[11px] text-slate-400 pt-0.5 w-6">{s.id}</span>
                <div className="min-w-0 flex-1">
                  <p className="text-[13px] font-medium text-slate-900">{s.title} <span className="font-normal text-slate-400">· {s.role_title} · {s.answers} answers</span></p>
                  <p className="text-[12px] text-slate-500 mt-0.5">{s.note}</p>
                  <p className="text-[11.5px] mt-1">{s.raters.length ? <span className="text-emerald-700">Rated by {s.raters.map(r => r.name).join(', ')}</span> : <span className="text-slate-400">Not rated by people yet: compared with its designed levels</span>}</p>
                </div>
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => setRating(s.id)}><PenLine size={13} /> {s.rated_by_me ? 'Edit my rating' : 'Rate'}</button>
              </div>
            ))}
          </Card>
        </div>

        <div className="space-y-6 xl:sticky xl:top-6">
          <Card title="Run the golden set">
            {running ? (
              <div className="space-y-3">
                <div className="flex items-center justify-between text-[13px]"><span className="text-slate-700">{live ? 'Running' : elsewhere ? 'Running elsewhere' : 'Paused run'}: {finished} of {running.progress.total}</span>{running.progress.failed > 0 && <Pill tone="rose">{running.progress.failed} failed</Pill>}</div>
                <div className="h-2 rounded-full bg-slate-900/[0.07] overflow-hidden"><div className="h-full bg-brand-500 transition-all" style={{ width: `${(finished / running.progress.total) * 100}%` }} /></div>
                {live?.last && <p className="text-[12px] text-slate-500">Last: {live.last.session_id}{live.last.variant ? ` (${live.last.variant})` : ''}, {live.last.status === 'done' ? live.last.recommendation : `failed: ${live.last.error}`}</p>}
                {live?.waitUntil && <p className="text-[12px] text-slate-400">Pausing between evaluations to stay inside free-tier rate limits.</p>}
                {elsewhere && <p className="text-[12px] text-slate-500">Another tab or the command line is running this{running.last_at ? `; last evaluation finished ${relativeTime(running.last_at)}` : ''}. Refresh to follow it.</p>}
                <div className="flex gap-2">
                  {!live && (elsewhere
                    ? <button type="button" className="btn btn-secondary btn-sm" onClick={load}><RefreshCw size={13} /> Refresh</button>
                    : <button type="button" className="btn btn-primary btn-sm" onClick={() => { setLive({ run: running }); drive(running); }}><Play size={13} /> Resume</button>)}
                  <button type="button" className="btn btn-ghost btn-sm text-rose-700" onClick={() => cancel(running.id)}><Square size={13} /> Cancel</button>
                </div>
              </div>
            ) : (
              <div className="space-y-3 text-[13px]">
                <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5" checked={options.noise} onChange={e => setOptions(o => ({ ...o, noise: e.target.checked }))} />
                  <span>Speech-to-text noise <span className="text-slate-400">(+{data.plan.noise}): the same answers garbled the way transcription does; ratings shouldn't move</span></span></label>
                <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5" checked={options.consistency} onChange={e => setOptions(o => ({ ...o, consistency: e.target.checked }))} />
                  <span>Repeat runs <span className="text-slate-400">(+{data.plan.consistency}): how much ratings move between identical runs</span></span></label>
                <p className="text-[12px] text-slate-500">{total} evaluations, about {Math.round((total * SEC_PER_EVALUATION) / 60)} minutes with free-tier pacing. Keep this page open while it runs; you can resume later.</p>
                <button type="button" className="btn btn-primary btn-sm" onClick={start}><FlaskConical size={13} /> Run the golden set</button>
              </div>
            )}
          </Card>

          <Card title="Reviewers on real interviews" description="Hiring managers and recruiters mark each AI rating as agree, too high or too low.">
            {data.feedback.total === 0 ? <p className="text-[13px] text-slate-500">No feedback yet. It appears as reviewers use the buttons on interview reviews.</p> : (
              <div className="space-y-2 text-[13px]">
                <p className="display text-[28px] leading-none tabular-nums">{pct(data.feedback.agreement)} <span className="text-[13px] font-sans text-slate-500">agree</span></p>
                <p className="text-slate-600">{data.feedback.total} verdict{data.feedback.total === 1 ? '' : 's'} on {data.feedback.interviews} interview{data.feedback.interviews === 1 ? '' : 's'}: {data.feedback.too_high} too high, {data.feedback.too_low} too low</p>
                {data.feedback.by_source?.coding?.total > 0 && (
                  <p className="text-[12px] text-slate-500">
                    Conversation ratings (the judges): {pct(data.feedback.by_source.conversation.agreement)} agree of {data.feedback.by_source.conversation.total} ·
                    coding task ratings (hidden tests and Defend): {pct(data.feedback.by_source.coding.agreement)} agree of {data.feedback.by_source.coding.total}
                  </p>
                )}
              </div>
            )}
          </Card>

          <Card title="What's being measured">
            <div className="space-y-2 text-[12.5px] text-slate-600">
              <p className="flex items-center gap-1.5"><Fingerprint size={13} /> Config <span className="font-mono">{data.config.fingerprint}</span> · golden set v{data.config.golden_set_version}</p>
              <p>Judges: {data.config.judge_models.map(j => j.replace(/^.*\//, '')).join(', ')}</p>
              <p>Weighted kappa compares ordered ratings: 1 is perfect agreement, 0 is chance. 0.70 or more is the target; differences of two points count four times as much as one.</p>
            </div>
          </Card>

          {data.runs.length > 0 && (
            <Card title="Recent runs" bodyClassName="divide-y divide-slate-100">
              {data.runs.map(r => (
                <div key={r.id} className="px-5 py-2.5 text-[12.5px] flex items-center gap-2">
                  <span className="text-slate-700">{formatDateTime(r.created_at)}</span>
                  <span className="text-slate-400 mr-auto">{r.created_by?.name}</span>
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
