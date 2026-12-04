import React, { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, Loader2 } from 'lucide-react';
import { navigate } from '../../lib/router';
import { BrandMark } from '../../components/visuals';
import ReplayView from '../../components/workspace/ReplayView';
import { interviewReplay, practiceReplay } from '../../components/workspace/clients';
import { readFocus } from '../../components/report/links';

/* Full-screen replay of a coding stage: an interview's (for reviewers) or a staff practice run's,
   opened at the moment a report linked to (?at=…&file=…&line=…&ref=…, components/report/links.js). */
export default function ReplayPage({ kind, id }) {
  const [data, setData] = useState(null);
  const focus = useMemo(() => readFocus(window.location.search), []);
  const [error, setError] = useState('');
  useEffect(() => { document.title = 'Replay · TalentOps'; }, []);
  useEffect(() => {
    (kind === 'practice' ? practiceReplay(id) : interviewReplay(id)).then(setData).catch(e => setError(e.message));
  }, [kind, id]);
  const back = kind === 'practice' ? `/practice/${id}` : `/manager/review/${id}`;

  return (
    <div className="h-screen flex flex-col bg-ink text-cream">
      <header className="flex items-center gap-3 px-4 h-12 border-b border-white/[0.07] shrink-0">
        <BrandMark size={22} />
        <span className="font-display text-[14px] font-medium">TalentOps</span>
        <span className="hidden sm:inline font-mono text-[10px] uppercase tracking-[0.14em] text-cream/40">/ {kind === 'practice' ? 'Practice run' : 'Interview'} · coding replay</span>
        <button type="button" onClick={() => navigate(back)}
          className="ml-auto h-8 px-3 inline-flex items-center gap-1.5 border border-white/15 hover:border-white/35 font-mono text-[10.5px] uppercase tracking-[0.12em]">
          <ArrowLeft size={13} /> Back
        </button>
      </header>
      {error ? <p className="m-auto text-[14px] text-rose-300 px-6 text-center">{error}</p>
        : !data ? <div className="m-auto flex items-center gap-2 text-cream/50 font-mono text-[11px] uppercase tracking-[0.14em]"><Loader2 size={14} className="animate-spin" /> Loading the replay</div>
          : <ReplayView data={data} focus={focus} />}
    </div>
  );
}
