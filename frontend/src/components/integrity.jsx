import React, { useEffect, useState } from 'react';
import { Maximize2, ShieldCheck } from 'lucide-react';

/* The integrity monitor on the candidate's page (app/rooms/integrity.py, docs/INTERVIEW_V2_PLAN.md §6):
   the coding exercise's full-screen gate and the lobby's list of what the page notes. The recording
   itself is useIntegrity.js. */

const FULLSCREEN_WAIT_MS = 4000;

/** The coding exercise runs in full screen. Out of it, the code is covered (and can't be typed into)
    until the candidate returns; the timer keeps running. A browser that refuses full screen, or can't
    do it, gets the exercise in the window instead, and the report says so. */
export function FullscreenGate({ record, active, children }) {
  const supported = Boolean(document.fullscreenEnabled);
  const [full, setFull] = useState(() => Boolean(document.fullscreenElement));
  const [entered, setEntered] = useState(false);          // this page has been in full screen
  const [refused, setRefused] = useState(false);
  const [escHeld, setEscHeld] = useState(false);          // Esc is kept for the editor: hold it to leave
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!active) return undefined;
    record({ type: 'fullscreen', state: supported ? (document.fullscreenElement ? 'on' : 'off') : 'unavailable' });
    if (!supported) return undefined;
    const onChange = () => {
      const on = Boolean(document.fullscreenElement);
      setFull(on);
      if (on) { setEntered(true); setRefused(false); }    // a request taken as refused went through after all
      record({ type: 'fullscreen', state: on ? 'on' : 'off' });
    };
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, [active, supported, record]);

  // The exercise is over (or the page moves on): give the screen back.
  useEffect(() => {
    if (active) return undefined;
    const leave = () => {
      navigator.keyboard?.unlock?.();
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    };
    leave();
    return undefined;
  }, [active]);
  useEffect(() => () => {
    navigator.keyboard?.unlock?.();
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  }, []);

  const enter = async () => {
    setBusy(true);
    try {
      // A request the browser never answers (some embedded browsers) counts as refused after a few
      // seconds, so the candidate is never stuck behind the cover.
      await Promise.race([document.documentElement.requestFullscreen({ navigationUI: 'hide' }),
        new Promise((_, reject) => { setTimeout(() => reject(new Error('no answer')), FULLSCREEN_WAIT_MS); })]);
      try { await navigator.keyboard?.lock?.(['Escape']); setEscHeld(Boolean(navigator.keyboard?.lock)); } catch { /* Esc leaves full screen */ }
    } catch {
      setRefused(true);
      record({ type: 'fullscreen', state: 'refused' });
    } finally {
      setBusy(false);
    }
  };

  const covered = active && supported && !full && !refused;
  return (
    <div className="relative flex-1 min-h-0 flex flex-col">
      {refused && active && (
        <p className="shrink-0 px-4 py-1.5 border-b border-amber-400/20 bg-amber-500/[0.08] text-[12px] text-amber-200/90">
          Your browser didn't allow full screen, so the exercise runs in this window. The hiring team will see that.
        </p>
      )}
      <div className="flex-1 min-h-0 flex flex-col" inert={covered}>{children}</div>
      {covered && (
        <div role="dialog" aria-modal="true" aria-labelledby="fullscreen-title"
          className="absolute inset-0 z-30 flex items-center justify-center p-6 bg-ink/[0.97]">
          <div className="max-w-[440px] text-center animate-fade-up">
            <Maximize2 size={30} strokeWidth={1.5} className="mx-auto text-signal-300" />
            <h2 id="fullscreen-title" className="display text-[30px] mt-5">
              {entered ? 'You left full screen.' : 'The coding exercise runs in full screen.'}
            </h2>
            <p className="mt-4 text-[14px] leading-relaxed text-cream/60">
              {entered
                ? 'Your code stays covered until you return. The timer keeps running, and the hiring team sees how long you were out of full screen.'
                : 'Out of full screen your code is covered, and the hiring team sees how long you were out of it. The timer keeps running either way.'}
            </p>
            <button type="button" onClick={enter} disabled={busy} autoFocus className="cta mt-8 w-full disabled:opacity-50">
              <span className="flex-1">{entered ? 'Return to full screen' : 'Enter full screen'}</span><span><Maximize2 size={15} /></span>
            </button>
            {escHeld && <p className="mt-4 text-[12px] text-cream/40">Esc is kept for the editor. Press and hold Esc to leave full screen.</p>}
          </div>
        </div>
      )}
    </div>
  );
}

/** The lobby's list of what the page notes, shown before the candidate agrees to it. */
export function IntegrityNotice({ coding }) {
  const notes = [
    'When you leave this page or switch to another window, and for how long.',
    'Whether a second screen is connected (Chrome and Edge report this).',
    'If you type an answer: how much text was pasted into it, and whether it came from this interview (never what you copied).',
    ...(coding ? [
      'The coding exercise runs in full screen: when you leave it, and for how long.',
      'Text pasted into the editor, and whether it came from your own files, the tickets, the assistant or elsewhere; and text that appears faster than anyone types.',
    ] : []),
  ];
  return (
    <div className="mt-3 border border-white/10 p-4">
      <p className="flex items-center gap-2 text-[13px] text-cream/85"><ShieldCheck size={14} className="text-signal-300 shrink-0" />What this page notes for the hiring team</p>
      <ul className="mt-2.5 space-y-1.5 pl-4 list-disc marker:text-cream/25 text-[12.5px] leading-relaxed text-cream/55">
        {notes.map(n => <li key={n}>{n}</li>)}
      </ul>
      <p className="mt-3 text-[12.5px] leading-relaxed text-cream/55">No camera and no screen recording. Nothing it notes changes your score; a person on the hiring team looks at it.</p>
    </div>
  );
}
