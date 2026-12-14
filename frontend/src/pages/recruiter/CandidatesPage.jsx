import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Search, UserPlus, Upload, CheckCircle2, Circle, CalendarPlus, FileText, Users } from 'lucide-react';
import { api } from '../../lib/api';
import { PageHeader, Card, EmptyState, Loading, Notice, Modal, Spinner, StatusBadge, DecisionBadge, Avatar } from '../../components/ui';
import { ScheduleModal, useInterviews } from '../../components/interviews';
import { MatchBadge } from '../../components/hiring';

const STEPS = [
  { id: 'upload', label: 'Upload and parse resume' },
  { id: 'intake', label: 'Build the role rubric' },
  { id: 'screening', label: 'Screen against the role' },
  { id: 'coordination', label: 'Ready to schedule' },
];

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(',')[1] || '');
    r.onerror = reject;
    r.readAsDataURL(file);
  });
}

function AddCandidateModal({ open, onClose, onAdded, onSchedule }) {
  const [file, setFile] = useState(null);
  const [role, setRole] = useState('');
  const [requirements, setRequirements] = useState('');
  const [done, setDone] = useState([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);

  useEffect(() => { if (open) { setFile(null); setRole(''); setRequirements(''); setDone([]); setError(''); setResult(null); setRunning(false); } }, [open]);

  const submit = async (e) => {
    e.preventDefault();
    setError('');
    if (!file) return setError('Choose a resume file (PDF, DOCX or TXT).');
    if (file.size > 3 * 1024 * 1024) return setError('Resumes must be 3 MB or smaller.');
    if (!role.trim()) return setError('Enter the role you are hiring for.');
    setRunning(true);
    try {
      const upload = await api('/api/upload_resume', { method: 'POST', body: { file_name: file.name, content: await readFileAsBase64(file) } });
      setDone(['upload']);
      const res = await api('/api/run/stream', { method: 'POST', raw: true, body: { goal: role.trim(), standard: requirements.trim() || role.trim(), corpus: [{ id: upload.candidate_id }] } });
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `Screening failed (${res.status})`);
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let runId = '';
      let failed = '';
      let screening = null;
      for (;;) {
        const { value, done: finished } = await reader.read();
        if (finished) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop();
        for (const line of lines) {
          if (!line.trim()) continue;
          const msg = JSON.parse(line);
          if (msg.type === 'update' && STEPS.some(s => s.id === msg.node)) {
            if (msg.stage === 'DEBRIEF') failed = 'Screening could not complete for this resume.';
            else setDone(d => (d.includes(msg.node) ? d : [...d, msg.node]));
          }
          if (msg.node === 'screening' && msg.results?.screening) screening = msg.results.screening;
          if (msg.type === 'error') failed = msg.error;
          if (msg.type === 'complete') runId = msg.run_id;
        }
      }
      if (failed) setError(`${failed} The candidate was still added — you can schedule them manually.`);
      setResult({ ...upload, runId: failed ? '' : runId, screening });
      onAdded?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setRunning(false);
    }
  };

  return (
    <Modal open={open} onClose={running ? () => {} : onClose} title="Add a candidate"
      footer={result ? <>
        <button type="button" className="btn btn-secondary" onClick={onClose}>Close</button>
        <button type="button" className="btn btn-primary" onClick={() => onSchedule({ candidateId: result.candidate_id, roleTitle: role, jobDescription: requirements, runId: result.runId })}><CalendarPlus size={16} /> Schedule interview</button>
      </> : <>
        <button type="button" className="btn btn-secondary" onClick={onClose} disabled={running}>Cancel</button>
        <button type="submit" form="add-cand" className="btn btn-primary" disabled={running}>{running && <Spinner size={16} className="text-white" />} Add and screen</button>
      </>}>
      <form id="add-cand" onSubmit={submit} className="space-y-4">
        {error && <Notice tone={result ? 'warning' : 'error'}>{error}</Notice>}
        {!running && !result && (
          <>
            <div>
              <label htmlFor="c-file" className="label">Resume</label>
              <label htmlFor="c-file" className="flex items-center gap-3 rounded-lg border-2 border-dashed border-slate-300 px-4 py-5 cursor-pointer hover:border-brand-400 hover:bg-brand-50/40">
                <span className="rounded-lg bg-slate-100 p-2 text-slate-600">{file ? <FileText size={18} /> : <Upload size={18} />}</span>
                <span className="text-body">{file ? <span className="font-medium text-slate-900">{file.name}</span> : <><span className="font-medium text-brand-700">Choose a file</span> <span className="text-slate-600">— PDF, DOCX or TXT</span></>}</span>
              </label>
              <input id="c-file" type="file" accept=".pdf,.docx,.txt,.md" className="sr-only" onChange={e => setFile(e.target.files?.[0] || null)} />
            </div>
            <div>
              <label htmlFor="c-role" className="label">Role</label>
              <input id="c-role" className="input" placeholder="e.g. Senior Backend Engineer" value={role} onChange={e => setRole(e.target.value)} />
            </div>
            <div>
              <label htmlFor="c-req" className="label">Requirements <span className="font-normal text-slate-500">(used to screen and to build the interview rubric)</span></label>
              <textarea id="c-req" rows={3} className="input" placeholder="Must-have skills, experience level, responsibilities…" value={requirements} onChange={e => setRequirements(e.target.value)} />
            </div>
          </>
        )}
        {(running || result) && (
          <ol className="space-y-3">
            {STEPS.map((s, i) => {
              const isDone = done.includes(s.id);
              const isCurrent = running && !isDone && done.length === i;
              return (
                <li key={s.id} className="flex items-center gap-3 text-body">
                  {isDone ? <CheckCircle2 size={18} className="text-emerald-500" /> : isCurrent ? <Spinner size={18} className="text-brand-500" /> : <Circle size={18} className="text-slate-300" />}
                  <span className={isDone ? 'text-slate-900' : 'text-slate-600'}>{s.label}</span>
                </li>
              );
            })}
          </ol>
        )}
        {result && (
          <div className="rounded-lg bg-slate-50 border border-slate-200 p-3 text-body">
            <p className="font-medium text-slate-900">{result.candidate_name}</p>
            <p className="text-slate-600">{result.email || 'No email found in the resume — add one before inviting.'}</p>
            {result.screening && <div className="mt-3 space-y-1.5"><MatchBadge screening={result.screening} /><p className="text-slate-700">{result.screening.summary}</p>
              {result.screening.gaps?.length > 0 && <ul className="list-disc pl-4 text-slate-700">{result.screening.gaps.map((g, i) => <li key={i}>{g}</li>)}</ul>}</div>}
          </div>
        )}
      </form>
    </Modal>
  );
}

export default function CandidatesPage() {
  const [candidates, setCandidates] = useState(null);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [adding, setAdding] = useState(() => new URLSearchParams(window.location.search).get('add') === '1');
  const [schedule, setSchedule] = useState(null);
  const { interviews, reload } = useInterviews({ poll: 0 });

  const load = useCallback(() => api('/api/candidates').then(d => setCandidates(d.candidates)).catch(e => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  const latestByCandidate = useMemo(() => {
    const map = {};
    for (const iv of interviews) {
      if (iv.status === 'CANCELLED') continue;
      const prev = map[iv.candidate_id];
      if (!prev || (iv.slot_iso || iv.created_at || '') > (prev.slot_iso || prev.created_at || '')) map[iv.candidate_id] = iv;
    }
    return map;
  }, [interviews]);

  const filtered = (candidates || []).filter(c => {
    const q = query.trim().toLowerCase();
    return !q || [c.name, c.email, ...(c.skills || [])].some(v => String(v || '').toLowerCase().includes(q));
  });

  return (
    <>
      <PageHeader title="Candidates" description="Add resumes, screen them against a role, and schedule AI interviews."
        actions={<button type="button" className="btn btn-primary" onClick={() => setAdding(true)}><UserPlus size={16} /> Add candidate</button>} />
      {error && <div className="mb-4"><Notice tone="error">{error}</Notice></div>}
      <Card bodyClassName="p-0">
        <div className="p-4 border-b border-slate-100">
          <div className="relative max-w-sm">
            <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input type="search" className="input pl-9" placeholder="Search name, email or skill" value={query} onChange={e => setQuery(e.target.value)} aria-label="Search candidates" />
          </div>
        </div>
        {candidates === null ? <Loading /> : filtered.length === 0 ? (
          <EmptyState icon={Users} title={candidates.length ? 'No matching candidates' : 'No candidates yet'} description={candidates.length ? 'Try a different search.' : 'Add a resume to get started.'} />
        ) : (
          <ul className="divide-y divide-slate-100">
            {filtered.map(c => {
              const iv = latestByCandidate[c.id];
              return (
                <li key={c.id} className="flex flex-col sm:flex-row sm:items-center gap-3 px-5 py-3.5">
                  <div className="flex items-center gap-3 min-w-0 flex-1">
                    <Avatar name={c.name} />
                    <div className="min-w-0">
                      <p className="text-body font-medium text-slate-900 truncate">{c.name}</p>
                      <p className="text-caption text-slate-600 truncate">{c.email || 'No email on file'}</p>
                      {c.skills?.length > 0 && (
                        <div className="flex flex-wrap gap-1 mt-1.5">
                          {c.skills.slice(0, 5).map(s => <span key={s} className="badge bg-slate-100 text-slate-600">{s}</span>)}
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-3 sm:justify-end">
                    {iv ? (iv.status === 'COMPLETED' ? <DecisionBadge decision={iv.decision?.decision} /> : <StatusBadge status={iv.status} />)
                      : <span className="text-caption text-slate-500">Not scheduled</span>}
                    <button type="button" className="btn btn-secondary btn-sm" disabled={!c.email} title={c.email ? '' : 'Add an email address first'}
                      onClick={() => setSchedule({ candidateId: c.id })}><CalendarPlus size={14} /> Schedule</button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </Card>

      <AddCandidateModal open={adding} onClose={() => setAdding(false)} onAdded={load}
        onSchedule={(preset) => { setAdding(false); setSchedule(preset); }} />
      <ScheduleModal open={Boolean(schedule)} onClose={() => setSchedule(null)} onScheduled={() => reload()}
        candidateId={schedule?.candidateId} roleTitle={schedule?.roleTitle} jobDescription={schedule?.jobDescription} runId={schedule?.runId} />
    </>
  );
}
