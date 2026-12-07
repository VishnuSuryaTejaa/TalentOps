import React, { useEffect, useState } from 'react';
import { Scale, ShieldCheck, FlaskConical, ArrowRight } from 'lucide-react';
import { api } from '../../lib/api';
import { PageHeader, Card, EmptyState, Loading, Notice, Pill, Tabs } from '../../components/ui';

/* Fairness: who passes each hiring stage, group by group (adverse impact, the four-fifths rule).
   GET /api/fairness/adverse-impact returns group counts only, never one person's answers.
   A gap is a reason to look at a stage, not proof of bias, so every reading says how sure the
   numbers allow it to be. Findings come first; the tables behind them are one click away. */

const pct = (v) => (v == null ? '—' : `${Math.round(v * 100)}%`);

// How a comparison reads: [words, Pill tone, bar colour]. The words carry it; colour only repeats it.
function reading(verdict, reason) {
  if (verdict === 'flag') return ['Review this stage', 'rose', 'bg-rose-600'];
  if (verdict === 'review') return [reason === 'large_numbers' ? 'Small gap, many people' : 'Too few to conclude', 'amber', 'bg-amber-600'];
  if (verdict === 'ok') return ['Within four-fifths', 'emerald', 'bg-slate-700'];
  if (verdict === 'reference') return ['Comparison group', 'slate', 'bg-slate-700'];
  return ['Not compared', 'slate', 'bg-slate-400'];
}

// What a grouping's tab says when none of its tables needs a look.
const STATUS_NOTE = { ok: 'No gap', insufficient: 'Not enough people', pooled_only: 'All jobs only' };

// A group's pass rate as a bar, with a line at four-fifths of the comparison group's rate.
function RateBar({ rate, line, bar }) {
  return (
    <div className="flex items-center gap-3">
      <div className="relative flex-1 min-w-[7rem] h-2 rounded-full bg-slate-900/[0.07]" aria-hidden="true">
        <div className={`h-full rounded-full ${bar}`} style={{ width: `${(rate || 0) * 100}%` }} />
        {line != null && <span className="absolute -top-1 -bottom-1 w-0.5 bg-slate-950" style={{ left: `${line * 100}%` }} />}
      </div>
      <span className="w-10 text-right font-medium text-slate-900">{pct(rate)}</span>
    </div>
  );
}

// One stage. The table needs about 48rem to show every column, so it appears only where the card is
// that wide (a container query, not the screen width: the card is narrow beside the side column).
// Anywhere narrower, each group is a block with its reading on top, so nothing scrolls sideways.
function StageTable({ id, table, k }) {
  const reference = table.rows.find(r => r.verdict === 'reference');
  const line = reference ? reference.rate * 0.8 : null;        // four-fifths of the comparison group's pass rate
  return (
    <section id={id} className="@container scroll-mt-28 px-5 py-4">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 className="text-body font-semibold text-slate-900">{table.stage_label}</h3>
        <p className="text-caption text-slate-600 tabular-nums">
          {table.entered === 0 ? 'Nobody has reached this stage yet' : `${table.passed} of ${table.entered} passed (${pct(table.rate)})`}
        </p>
      </div>
      {table.rows.length === 0 ? (
        <p className="mt-2 text-ui text-slate-600">{table.message}</p>
      ) : (
        <>
          <ul className="mt-1 @3xl:hidden">
            {table.rows.map(r => {
              const [words, tone, bar] = reading(r.verdict, r.reason);
              return (
                <li key={r.key} className="py-3 border-b hairline last:border-0">
                  <div className="flex items-start justify-between gap-3">
                    <p className="text-ui font-medium text-slate-900">{r.label}</p>
                    <Pill tone={tone} className="shrink-0">{words}</Pill>
                  </div>
                  <div className="mt-2 text-ui"><RateBar rate={r.rate} line={line} bar={bar} /></div>
                  <p className="mt-1.5 text-caption text-slate-600">{r.passed} of {r.entered} passed{r.ratio == null ? '' : ` · impact ratio ${r.ratio.toFixed(2)}`}</p>
                </li>
              );
            })}
          </ul>
          <div className="mt-3 hidden @3xl:block overflow-x-auto">
            <table className="w-full text-ui">
              <thead>
                <tr className="text-left border-b hairline">
                  <th className="py-2 pr-4">Group</th>
                  <th className="py-2 pr-4 text-right">People</th>
                  <th className="py-2 pr-4 text-right">Passed</th>
                  <th className="py-2 pr-4 w-[32%]">Pass rate</th>
                  <th className="py-2 pr-4 text-right whitespace-nowrap">Impact ratio</th>
                  <th className="py-2">Reading</th>
                </tr>
              </thead>
              <tbody>
                {table.rows.map(r => {
                  const [words, tone, bar] = reading(r.verdict, r.reason);
                  return (
                    <tr key={r.key} className="border-b hairline last:border-0">
                      <td className="py-2.5 pr-4 text-slate-900"><span className="block min-w-[9rem]">{r.label}</span></td>
                      <td className="py-2.5 pr-4 text-right text-slate-700">{r.entered}</td>
                      <td className="py-2.5 pr-4 text-right text-slate-700">{r.passed}</td>
                      <td className="py-2.5 pr-4"><RateBar rate={r.rate} line={line} bar={bar} /></td>
                      <td className="py-2.5 pr-4 text-right text-slate-700">{r.ratio == null ? '—' : r.ratio.toFixed(2)}</td>
                      <td className="py-2.5"><Pill tone={tone}>{words}</Pill></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {table.message && <p className="mt-2 text-caption text-slate-600">{table.message}</p>}
        </>
      )}
      {table.hidden_small_groups && (
        <p className="mt-2 flex items-center gap-1.5 text-caption text-slate-600">
          <ShieldCheck size={13} className="shrink-0 text-slate-500" /> Groups of fewer than {k} people are not shown on their own.
        </p>
      )}
    </section>
  );
}

export default function FairnessPage() {
  const [sample, setSample] = useState(false);
  const [jobId, setJobId] = useState('');
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [tab, setTab] = useState('gender');

  useEffect(() => {
    let stale = false;
    setError('');
    const query = sample ? '?sample=true' : jobId ? `?job_id=${encodeURIComponent(jobId)}` : '';
    api(`/api/fairness/adverse-impact${query}`)
      .then(d => { if (!stale) setData(d); })
      .catch(e => { if (!stale) setError(e.message); });
    return () => { stale = true; };
  }, [sample, jobId]);

  const show = (finding) => {                                   // from a finding to the table behind it
    setTab(finding.dimension);
    requestAnimationFrame(() => document.getElementById(`fair-${finding.dimension}-${finding.stage}`)
      ?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  };

  const header = (
    <PageHeader title="Fairness"
      description="Who passes each hiring stage, group by group. A gap is a reason to look closer at a stage; it is not proof of bias."
      actions={<>
        {!sample && data?.jobs?.length > 0 && (
          <select aria-label="Job" className="input w-64" value={jobId} onChange={e => setJobId(e.target.value)}>
            <option value="">All jobs</option>
            {data.jobs.map(j => <option key={j.id} value={j.id}>{j.title} · {j.applications} {j.applications === 1 ? 'application' : 'applications'}</option>)}
          </select>
        )}
        <button type="button" className="btn btn-secondary" aria-pressed={sample} onClick={() => { setSample(s => !s); setJobId(''); }}>
          <FlaskConical size={15} /> {sample ? 'Back to real data' : 'Show sample data'}
        </button>
      </>} />
  );

  if (!data) return <>{header}{error ? <Notice tone="error">{error}</Notice> : <Card><Loading /></Card>}</>;

  const dimension = data.dimensions.find(d => d.id === tab) || data.dimensions[0];
  const comparable = data.dimensions.some(d => d.stages.some(t => t.rows.length > 0));
  const tabs = data.dimensions.map(d => {
    const findings = data.findings.filter(f => f.dimension === d.id).length;
    return { id: d.id, label: d.label, ...(findings ? { count: findings } : { note: STATUS_NOTE[d.status] }) };
  });

  return (
    <>
      {header}
      {error && <div className="mb-4"><Notice tone="error" onClose={() => setError('')}>{error}</Notice></div>}
      {data.sample && (
        <div className="mb-6">
          <Notice tone="warning">
            <strong className="font-semibold">Sample data.</strong> {data.people} made-up applicants with two patterns built in: people who typed their answers
            are recommended far less often by the AI interview, and women are shortlisted a little less often. Nothing here describes a real person.
          </Notice>
        </div>
      )}

      {data.people === 0 ? (
        <Card>
          <EmptyState icon={Scale} title="No applications to count yet"
            description="This page fills in as people apply, are interviewed and get a decision. Open the sample to see how it reads."
            action={<button type="button" className="btn btn-primary" onClick={() => setSample(true)}><FlaskConical size={15} /> Show sample data</button>} />
        </Card>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-3 gap-6 items-start">
          <div className="xl:col-span-2 space-y-6 min-w-0">
            <Card title={<>Findings <span className="count ml-1.5 align-middle">{data.findings.length}</span></>}
              description="Stages where a group passes less often than the group it is compared with."
              bodyClassName={data.findings.length ? '' : 'p-5'}>
              {data.findings.length === 0 ? (
                comparable ? (
                  <p className="text-ui text-slate-600">No group is below four-fifths of its comparison group at any stage with enough people to compare.</p>
                ) : (
                  <div className="flex flex-col sm:flex-row sm:items-center gap-3">
                    <p className="flex-1 text-ui text-slate-600">Not enough people yet to compare groups at any stage. A comparison needs two groups of {data.k} or more people who reached the same stage.</p>
                    {!data.sample && <button type="button" className="btn btn-secondary btn-sm shrink-0" onClick={() => setSample(true)}><FlaskConical size={13} /> Show sample data</button>}
                  </div>
                )
              ) : (
                <ul className="divide-y divide-slate-100">
                  {data.findings.map(f => {
                    const [words, tone] = reading(f.verdict, f.reason);
                    return (
                      <li key={`${f.dimension}-${f.stage}-${f.group}`} className="px-5 py-4 flex flex-col sm:flex-row sm:items-start gap-3">
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <Pill tone={tone}>{words}</Pill>
                            <p className="text-ui font-medium text-slate-900">{f.dimension_label} · {f.stage_label}</p>
                          </div>
                          <p className="mt-1.5 text-ui text-slate-600 leading-relaxed">{f.text}</p>
                        </div>
                        <button type="button" className="btn btn-ghost btn-sm shrink-0" onClick={() => show(f)}>See the table <ArrowRight size={13} /></button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </Card>

            <div>
              <Tabs tabs={tabs} value={dimension.id} onChange={setTab} />
              <Card className="mt-4" bodyClassName="divide-y divide-slate-100">
                <div className="px-5 py-3 flex flex-wrap items-center gap-x-5 gap-y-1 text-caption text-slate-600">
                  <span>{dimension.source === 'self_id' ? 'From the two optional questions on the application form.' : 'From the interview record. No self-identification is used.'}</span>
                  {dimension.stages.some(t => t.rows.length > 0) && (
                    <span className="inline-flex items-center gap-2"><span className="inline-block w-0.5 h-3 bg-slate-950" aria-hidden="true" /> The line on each bar is four-fifths of the comparison group's pass rate</span>
                  )}
                </div>
                {dimension.status === 'pooled_only' ? (
                  <div className="p-5">
                    <Notice tone="info">
                      {dimension.label} is shown for all jobs together only. With one job's numbers, a small group could be worked out by comparing this view with the all-jobs view.{' '}
                      <button type="button" className="link font-medium" onClick={() => setJobId('')}>Show all jobs</button>
                    </Notice>
                  </div>
                ) : dimension.stages.every(t => t.rows.length === 0) ? (
                  <div className="px-5 py-4">
                    <p className="text-ui text-slate-600">No stage has two groups of {data.k} or more people yet, so there is nothing to compare here.</p>
                    <ul className="mt-3 space-y-1.5">
                      {dimension.stages.map(t => (
                        <li key={t.stage} className="flex flex-wrap items-baseline justify-between gap-x-4 text-ui">
                          <span className="text-slate-900">{t.stage_label}</span>
                          <span className="text-caption text-slate-600 tabular-nums">{t.entered === 0 ? 'Nobody yet' : `${t.passed} of ${t.entered} passed (${pct(t.rate)})`}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : dimension.stages.map(t => <StageTable key={t.stage} id={`fair-${dimension.id}-${t.stage}`} table={t} k={data.k} />)}
              </Card>
            </div>
          </div>

          <div className="space-y-6 xl:sticky xl:top-20 xl:max-h-[calc(100vh-9rem)] xl:overflow-y-auto">
            <Card title="Hiring stages" description={data.job_id ? 'This job, all groups together.' : 'All groups together.'} bodyClassName="divide-y divide-slate-100">
              {data.stages.map(s => (
                <div key={s.id} className="px-5 py-3">
                  <div className="flex items-baseline justify-between gap-3">
                    <p className="text-ui font-medium text-slate-900">{s.label}</p>
                    {s.entered > 0 && <p className="text-ui font-medium text-slate-900 tabular-nums">{pct(s.rate)}</p>}
                  </div>
                  <p className="mt-0.5 text-caption text-slate-600 tabular-nums">{s.entered === 0 ? 'Nobody yet' : `${s.passed} of ${s.entered} passed`}</p>
                  <p className="mt-1 text-caption text-slate-500">{s.counts}</p>
                </div>
              ))}
            </Card>

            <Card title="Who answered the optional questions">
              <p className="stat text-page text-slate-950">{data.self_id.answered}<span className="text-ui font-normal tracking-normal text-slate-600"> of {data.self_id.applications} applicants</span></p>
              <p className="mt-3 text-ui text-slate-600">Gender and age come from two optional questions on the application form. People who chose not to say are counted in each stage's totals and never compared.</p>
            </Card>

            <Card title="How to read this page">
              <dl className="space-y-3 text-ui text-slate-600">
                <div>
                  <dt className="font-medium text-slate-900">Impact ratio</dt>
                  <dd className="mt-0.5">A group's pass rate divided by the pass rate of the comparison group, the group that passes most often. Below 0.80 (four-fifths) is the usual sign to look closer. It is a rule of thumb, not a legal finding.</dd>
                </div>
                <div>
                  <dt className="font-medium text-slate-900">Small numbers</dt>
                  <dd className="mt-0.5">With few people a gap can be chance. A stage is marked for review only when the gap is statistically significant (Fisher's exact test, p below 0.05) and would remain if one decision changed.</dd>
                </div>
                <div>
                  <dt className="font-medium text-slate-900">Privacy</dt>
                  <dd className="mt-0.5">Answers are kept apart from applications and never shown per person. A group of fewer than {data.k} is not shown on its own, and a stage compares nothing until two groups of {data.k} or more have reached it.</dd>
                </div>
              </dl>
            </Card>
          </div>
        </div>
      )}
    </>
  );
}
