import React, { useEffect, useRef, useState } from 'react';
import { MIN_CODING_WIDTH } from './preflightChecks';
import { AlertTriangle, ArrowLeft, ArrowRight, CheckCircle2, Clock, Flag, Minus, Play, Send, Sparkles, Volume2, X, XCircle } from 'lucide-react';

/* The lobby's pre-flight check (app/rooms/accommodations.py, docs/INTERVIEW_V2_PLAN.md §4): the speaker,
   the browser and the screens, the rules for AI, and in coding formats a one-minute tour of the
   workspace. The microphone check itself is in InterviewRoom.jsx. What these find is sent with the start
   of the interview and shown to the hiring team; none of it is scored. */

function playChime() {
  return new Promise(resolve => {
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      const ctx = new Ctx();
      const gain = ctx.createGain();
      gain.connect(ctx.destination);
      [523.25, 659.25].forEach((f, i) => {                 // two soft notes
        const o = ctx.createOscillator();
        const g = ctx.createGain();
        const t = ctx.currentTime + i * 0.28;
        o.frequency.value = f;
        g.gain.setValueAtTime(0.0001, t);
        g.gain.exponentialRampToValueAtTime(0.25, t + 0.03);
        g.gain.exponentialRampToValueAtTime(0.0001, t + 0.5);
        o.connect(g).connect(gain);
        o.start(t);
        o.stop(t + 0.55);
      });
      setTimeout(() => { ctx.close().catch(() => {}); resolve(); }, 900);
    } catch { resolve(); }
  });
}

// The speaker check's line. The server voice speaks it for any room (SPEAKER_TEST_LINE in speech_engine.py).
export const SPEAKER_TEST_LINE = 'This is how your interviewer will sound.';

function sayTestLine() {
  return new Promise(resolve => {
    const synth = window.speechSynthesis;
    if (!synth) { resolve(); return; }
    synth.cancel();
    const u = new SpeechSynthesisUtterance(SPEAKER_TEST_LINE);
    u.rate = 0.96;
    const guard = setTimeout(resolve, 6000);
    u.onend = () => { clearTimeout(guard); resolve(); };
    u.onerror = () => { clearTimeout(guard); resolve(); };
    synth.speak(u);
  });
}

function Row({ icon: Icon, tone = 'ok', children, note }) {
  const color = tone === 'ok' ? 'text-emerald-400' : tone === 'warn' ? 'text-amber-300' : tone === 'bad' ? 'text-rose-300' : 'text-cream/60';
  return (
    <li className="flex items-start gap-2.5 py-1.5">
      <Icon size={14} className={`mt-[3px] shrink-0 ${color}`} aria-hidden="true" />
      <span className="text-ui leading-relaxed text-cream/80">{children}{note && <span className="block text-cream/60">{note}</span>}</span>
    </li>
  );
}

/** Plays a chime and a spoken line, then asks whether they heard it. `state`: idle | playing | asked | heard | not_heard.
 *  `voice`: the interviewer's server voice, when there is one. Called in the click with the line, it returns
 *  the function that speaks it, so the line is fetched during the chime. Without it, the browser voice. */
export function SpeakerCheck({ state, onChange, voice }) {
  const play = async () => {
    const say = voice ? voice(SPEAKER_TEST_LINE) : sayTestLine;
    onChange('playing');
    await playChime();
    await say();
    onChange('asked');
  };
  const button = 'h-8 px-3 border border-white/15 hover:border-cream/50 text-caption font-medium text-cream/80 hover:text-cream transition-colors disabled:opacity-40';
  return (
    <div className="mt-3 border border-white/10 px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <Volume2 size={15} className={state === 'heard' ? 'text-emerald-400 shrink-0' : 'text-brand-400 shrink-0'} />
        <span className="flex-1 min-w-[140px] text-ui text-cream/80">
          {state === 'heard' ? 'Speaker working' : state === 'asked' ? 'Did you hear a chime and a voice?' : state === 'not_heard' ? 'No sound yet' : 'Speaker'}
        </span>
        {state === 'asked' ? (
          <span className="flex gap-2">
            <button type="button" className={button} onClick={() => onChange('heard')}>Yes, I heard it</button>
            <button type="button" className={button} onClick={() => onChange('not_heard')}>No</button>
          </span>
        ) : (
          <button type="button" className={`${button} inline-flex items-center gap-1.5`} onClick={play} disabled={state === 'playing'}>
            <Play size={11} />{state === 'playing' ? 'Playing…' : state === 'idle' ? 'Play a test sound' : 'Play again'}
          </button>
        )}
      </div>
      {state === 'not_heard' && (
        <p className="mt-2 text-caption leading-relaxed text-amber-200/90">
          Turn the volume up, or choose another output (headphones, speakers) in your computer's sound settings, then play it again.
          The questions also appear on screen, so you can still take the interview.
          <button type="button" className="ml-1 underline underline-offset-2 text-amber-100" onClick={() => onChange('heard')}>I hear it now</button>
        </p>
      )}
    </div>
  );
}

/** The browser and screen checks. `typed`: answers are typed (voice support doesn't matter then). */
export function BrowserChecks({ env, coding, typed, voiceSupported, browser }) {
  return (
    <ul className="mt-3 border border-white/10 px-4 py-2" aria-label="Browser checks">
      {!typed && (voiceSupported
        ? <Row icon={CheckCircle2}>Voice answers work in this browser.</Row>
        : <Row icon={XCircle} tone="bad" note="Use the latest Chrome or Edge, or type your answers instead.">This browser can't capture voice answers.</Row>)}
      {env.extended === true && <Row icon={AlertTriangle} tone="warn" note="Disconnect it before you join if you can. If it stays connected, the hiring team sees that it was.">A second screen is connected.</Row>}
      {env.extended === false && <Row icon={CheckCircle2}>One screen.</Row>}
      {env.extended === null && <Row icon={Minus} tone="neutral">This browser can't tell whether a second screen is connected; that's fine.</Row>}
      {coding && (env.fullscreen
        ? <Row icon={CheckCircle2}>Full screen works, for the coding exercise.</Row>
        : <Row icon={AlertTriangle} tone="warn" note="The exercise will run in this window instead, and the hiring team sees why.">This browser can't go full screen.</Row>)}
      {coding && (env.width >= MIN_CODING_WIDTH
        ? <Row icon={CheckCircle2}>The window is wide enough for the coding exercise.</Row>
        : <Row icon={AlertTriangle} tone="warn" note="Use a laptop or desktop, or make the window wider.">This window is narrow for the coding exercise.</Row>)}
      <li className="pt-1 pb-0.5 text-caption text-cream/60">{browser}</li>
    </ul>
  );
}

const MODE_RULE = {
  explain: 'The built-in assistant (Explain mode) explains code, errors and test output. It doesn’t write code.',
  pair: 'The built-in assistant (Pair mode) explains code, errors and tests, and can suggest small changes to the open file. You review each one before it’s applied.',
};

/** The rules for AI, shown before consent. `rules`: the coding exercise's assistant ({mode, max_messages,
    hypothesis_gate}, with the Build stage's own rules under `build` when a feature follows the tickets),
    or null in a format without one. `reading`: the interview has a Read stage (no assistant there). */
export function AiRules({ rules, coding, reading = false }) {
  const assistant = coding && rules && rules.mode !== 'off';
  const build = coding && rules?.build;
  return (
    <div className="mt-3 border border-white/10 p-4">
      <p className="flex items-center gap-2 text-ui text-cream"><Sparkles size={14} className="text-signal-300 shrink-0" />Rules for AI</p>
      <ul className="mt-2.5 space-y-1.5 pl-4 list-disc marker:text-cream/60 text-ui leading-relaxed text-cream/60">
        {reading && <li>When you read the code with the interviewer, there’s no assistant: just tell them what you find.</li>}
        {assistant && <li>{MODE_RULE[rules.mode] || MODE_RULE.explain} You have {rules.max_messages} messages {build ? 'for the bug tickets' : 'for the whole exercise'}.</li>}
        {assistant && rules.mode === 'pair' && rules.hypothesis_gate && <li>Before it suggests a change for a ticket, you write down what you think is wrong.</li>}
        {build && build.mode !== 'off' && (
          <li>For the feature after the tickets, it has {build.max_messages} messages of its own{build.mode === 'pair' && build.plan_gate ? ', and suggests changes once you’ve written a short plan' : ''}.</li>
        )}
        {build && build.mode === 'off' && assistant && <li>There’s no assistant for the feature after the tickets.</li>}
        {assistant && <li>The hiring team sees every message, and what you did with each suggestion.</li>}
        {coding && !assistant && <li>There’s no AI assistant in the coding exercise: the work is yours alone.</li>}
        <li>{coding ? 'Otherwise, answer on your own: no other AI tools' : 'Answer on your own: no AI tools'}, websites or help from anyone else during the interview.</li>
      </ul>
    </div>
  );
}

/* ── the workspace tour ─────────────────────────────────────────────────── */

const TOUR_TIME = 'about a minute';

function tourSteps(rules, defend, build, task) {
  const assistant = rules && rules.mode !== 'off';
  const forFeature = build && rules?.build && rules.build.mode !== 'off'
    ? ` For the feature it has ${rules.build.max_messages} messages of its own${rules.build.plan_gate ? ', once your plan is written' : ''}.` : '';
  return [
    { area: 'tickets', title: 'Tickets', text: 'Each ticket is a bug report about a small app. One is open at a time: the next opens when you fix it, or when its time runs out.' },
    { area: 'files', title: 'Files and the editor', text: `${task?.stack ? `The app is written in ${task.stack}. ` : ''}Open any file from the list. The editor saves your changes by itself every few seconds, so there’s nothing to save.` },
    { area: 'run', title: 'Run tests', text: 'Runs the app’s tests on your latest code (⌘ or Ctrl + Enter) and lists what fails. Writing a test that shows the bug is a good idea.' },
    { area: 'submit', title: 'Submit fix', text: 'Checks the open ticket with tests you can’t see. When it passes, the next ticket opens. If it doesn’t, keep going and submit again.' },
    build && { area: 'feature', title: 'Then a feature', text: 'After the tickets comes a small feature, in the same code. Write a short plan first, then build it, add tests for it and press Submit feature. Good tests are part of the work.' },
    assistant && { area: 'assistant', title: 'The AI assistant', text: `${MODE_RULE[rules.mode] || MODE_RULE.explain} You have ${rules.max_messages} messages.${rules.mode === 'pair' && rules.hypothesis_gate ? ' Before it suggests a change, you write down what you think is wrong.' : ''}${forFeature}` },
    { area: 'timer', title: 'Time and full screen', text: `The exercise runs in full screen with its own timer, and each ticket has a time box${build ? '; the feature has a timer of its own' : ''}. Finished early? Press I’m done.${defend ? ' Afterwards, the interviewer asks a few questions about your work.' : ''}` },
  ].filter(Boolean);
}

/** A schematic of the coding workspace; `area` is lit, the rest dimmed. `files`: a few of the task's own. */
function WorkspaceSketch({ area, assistant, files }) {
  const shown = files?.length ? files : ['app/orders.py', 'app/main.py', 'tests/test_orders.py'];
  const lit = (a) => (a === area || (a === 'tickets' && area === 'feature') ? 'opacity-100 ring-2 ring-brand-500 ring-offset-2 ring-offset-ink' : 'opacity-35');
  const chip = 'inline-flex items-center gap-1 h-6 px-2 border border-white/15 font-mono text-[8.5px] uppercase tracking-[0.08em] text-cream/80 transition-opacity';
  return (
    <div className="border border-white/10 bg-ink-2/70 select-none" aria-hidden="true">
      <div className="flex items-center gap-1.5 px-2.5 h-9 border-b border-white/[0.07]">
        <span className={`font-mono text-[8.5px] uppercase tracking-[0.08em] text-cream/60 transition-opacity ${lit('tickets')}`}>Ticket 1 of 3</span>
        <span className={`${chip} ml-auto ${lit('timer')}`}><Clock size={9} />14:32</span>
        {assistant && <span className={`${chip} ${lit('assistant')}`}><Sparkles size={9} />Assistant</span>}
        <span className={`${chip} ${lit('run')}`}><Play size={9} />Run tests</span>
        <span className={`${chip} bg-brand-500/80 border-brand-500 ${lit('submit')}`}><Send size={9} />Submit fix</span>
        <span className={`${chip} ${lit('timer')}`}><Flag size={9} />I’m done</span>
      </div>
      <div className={`grid ${assistant ? 'grid-cols-[30%_1fr_26%]' : 'grid-cols-[32%_1fr]'} h-[170px] sm:h-[200px]`}>
        <div className="border-r border-white/[0.07] p-2 space-y-2 overflow-hidden">
          <div className={`transition-opacity ${lit('tickets')}`}>
            <p className="font-mono text-[8px] uppercase tracking-[0.08em] text-cream/60">Tickets</p>
            <div className="mt-1 border border-brand-500/40 bg-brand-500/[0.07] p-1.5"><div className="h-1.5 w-4/5 bg-cream/40" /><div className="mt-1 h-1 w-3/5 bg-cream/20" /></div>
            <div className="mt-1 border border-white/10 p-1.5"><div className="h-1.5 w-2/3 bg-cream/15" /></div>
          </div>
          <div className={`transition-opacity ${lit('files')}`}>
            <p className="font-mono text-[8px] uppercase tracking-[0.08em] text-cream/60">Files</p>
            {shown.map(f => <p key={f} className="font-mono text-[9px] text-cream/60 truncate">{f}</p>)}
          </div>
        </div>
        <div className="flex flex-col min-w-0">
          <div className={`flex-1 p-2 transition-opacity ${lit('files')}`}>
            <p className="font-mono text-[8.5px] text-cream/60 border-b border-white/[0.07] pb-1">{shown[0].split('/').pop()}</p>
            {[70, 55, 82, 40, 64, 30].map((w, i) => <div key={i} className="mt-1.5 h-1.5 bg-cream/15" style={{ width: `${w}%`, marginLeft: i % 3 ? 12 : 0 }} />)}
          </div>
          <div className={`h-[52px] border-t border-white/[0.07] p-2 transition-opacity ${lit('run')}`}>
            <p className="font-mono text-[8px] uppercase tracking-[0.08em] text-cream/60">Tests</p>
            <p className="mt-1 flex items-center gap-1.5 font-mono text-[8.5px] leading-none text-rose-300/90">✕<span className="h-1.5 w-2/5 bg-rose-300/30" /></p>
            <p className="mt-0.5 flex items-center gap-1.5 font-mono text-[8.5px] leading-none text-emerald-300/80">✓<span className="h-1.5 w-1/3 bg-emerald-300/25" /></p>
          </div>
        </div>
        {assistant && (
          <div className={`border-l border-white/[0.07] p-2 space-y-1.5 transition-opacity ${lit('assistant')}`}>
            <p className="font-mono text-[8px] uppercase tracking-[0.08em] text-cream/60">Assistant</p>
            <div className="ml-4 h-5 bg-brand-500/25" />
            <div className="mr-3 h-8 bg-white/[0.07]" />
            <div className="ml-6 h-4 bg-brand-500/25" />
          </div>
        )}
      </div>
    </div>
  );
}

/** The one-minute tour of the coding workspace, before the interview. onClose('done' | 'skipped'). */
export function WorkspaceTour({ rules, defend, build = false, task = null, onClose }) {
  const steps = tourSteps(rules, defend, build, task);
  const [i, setI] = useState(0);
  const nextRef = useRef(null);
  const step = steps[i];
  const last = i === steps.length - 1;
  useEffect(() => { nextRef.current?.focus(); }, [i]);
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose('skipped'); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-ink/90 backdrop-blur-sm">
      <div role="dialog" aria-modal="true" aria-labelledby="tour-title" className="w-full max-w-[720px] border border-white/10 bg-ink p-5 sm:p-7 animate-fade-up">
        <div className="flex items-center justify-between gap-4">
          <p className="text-caption text-signal-300">Workspace tour · step {i + 1} of {steps.length} · {TOUR_TIME}</p>
          <button type="button" onClick={() => onClose('skipped')} className="inline-flex items-center gap-1 text-ui font-medium text-cream/60 hover:text-cream">
            Skip <X size={12} />
          </button>
        </div>
        <div className="mt-5"><WorkspaceSketch area={step.area} assistant={Boolean(rules && rules.mode !== 'off')} files={task?.files} /></div>
        <h2 id="tour-title" className="display text-heading mt-6">{step.title}</h2>
        <p className="mt-2 text-body leading-relaxed text-cream/80 min-h-[66px]" aria-live="polite">{step.text}</p>
        <div className="mt-6 flex items-center gap-3">
          <span className="flex gap-1.5 flex-1" aria-hidden="true">
            {steps.map((s, k) => <span key={s.area} className={`h-1 w-6 ${k <= i ? 'bg-brand-500' : 'bg-white/12'}`} />)}
          </span>
          <button type="button" onClick={() => setI(k => Math.max(0, k - 1))} disabled={i === 0}
            className="h-10 px-4 border border-white/15 inline-flex items-center gap-1.5 text-ui font-medium text-cream/80 hover:text-cream disabled:opacity-30">
            <ArrowLeft size={13} /> Back
          </button>
          <button type="button" ref={nextRef} onClick={() => (last ? onClose('done') : setI(k => k + 1))}
            className="h-10 px-4 bg-brand-500 hover:bg-brand-400 text-ink inline-flex items-center gap-1.5 text-ui font-medium">
            {last ? 'Finish tour' : 'Next'} <ArrowRight size={13} />
          </button>
        </div>
      </div>
    </div>
  );
}

/** What has been arranged for the candidate, or how to ask. */
/* What has been arranged, and a way to ask for an adjustment: the room's "Need help?" sheet when `onAsk`
   is given (the candidate can write to the hiring team from the lobby), the invitation email otherwise. */
export function Adjustments({ labels, onAsk }) {
  const ask = onAsk && (
    <button type="button" onClick={onAsk} className="font-medium text-cream underline underline-offset-[3px] decoration-white/30 hover:decoration-cream">Tell the hiring team</button>
  );
  return labels?.length ? (
    <p className="text-ui leading-relaxed text-cream/60"><span className="text-cream/80">Arranged for you:</span> {labels.join(', ')}.{ask && <> Need something else? {ask}.</>}</p>
  ) : (
    <p className="text-ui leading-relaxed text-cream/60">Need an adjustment, such as extra time or typing instead of speaking? {ask ? <>{ask} before the interview.</> : 'Reply to your invitation email before the interview.'}</p>
  );
}
