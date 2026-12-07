import React, { useEffect, useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import { api } from '../../lib/api';
import { Link } from '../../lib/router';
import { Loading, Notice, PageHeader } from '../../components/ui';
import InterviewKitEditor from '../../components/InterviewKitEditor';

/** Hiring manager: review and approve the interview kit for one of their roles. */
export default function JobKitPage({ jobId }) {
  const [job, setJob] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => { api(`/api/jobs/${jobId}`).then(d => setJob(d.job)).catch(e => setError(e.message)); }, [jobId]);

  return (
    <>
      <Link to="/manager/requests" className="inline-flex items-center gap-1.5 text-body text-slate-600 hover:text-slate-800 mb-3"><ArrowLeft size={14} /> Hiring requests</Link>
      <PageHeader eyebrow="Interview kit" title={job ? job.title : 'Interview kit'}
        description="What every candidate for this role is asked, and how their answers are rated. Recruiting can schedule interviews once you approve it." />
      {error ? <Notice tone="error">{error}</Notice> : job ? <InterviewKitEditor jobId={jobId} /> : <Loading />}
    </>
  );
}
