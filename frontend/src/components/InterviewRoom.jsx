import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Mic, MicOff, PhoneOff, CheckCircle, XCircle, Loader2, Clock, RotateCcw, Keyboard, Send, Volume2, ArrowRight } from 'lucide-react';
import { BrandMark } from './visuals';
import WorkspaceView from './workspace/WorkspaceView';
import ReadCodeView from './workspace/ReadCodeView';
import { interviewClient } from './workspace/clients';
import { FullscreenGate, IntegrityNotice } from './integrity';
import { useIntegrity } from './useIntegrity';
import { Adjustments, AiRules, BrowserChecks, SpeakerCheck, WorkspaceTour } from './preflight';
import { HelpButton, HelpSheet, TeamReplyBanner, RateInterview } from './RoomHelp';
import { hasWritten } from '../lib/messages';
import { MIN_CODING_WIDTH, browserName, useDeviceChecks } from './preflightChecks';

/*
 * Candidate interview room.
 *
 * lobby ─(pre-flight: mic, speaker, browser, tour · consent + AI rules · room open)→ connecting → live → ended
 *
 * Answers are spoken, or typed: typed answers are an accommodation the recruiter arranged, or the
 * candidate's choice when their microphone can't be used (app/rooms/accommodations.py). Text pasted
 * into a typed answer is noted with the answer, for the integrity monitor (sizes only, never the text).
 *
 * Live loop: the interviewer's question is spoken (the server voice sentence by
 * sentence, or the browser voice as fallback) → the mic listens → when the candidate pauses
 * (SILENCE_MS, told by the speech model or by loudness) the answer is recorded,
 * transcribed (server Whisper/Deepgram, or browser speech recognition as
 * fallback) and sent → next question.
 *
 * Transport: one short HTTP request per turn (session/start, session/answer,
 * session/end, session/evaluate). The server keeps the interview state, so a
 * refresh or a dropped connection simply resumes where the candidate left off.
 */

const API_BASE = import.meta.env.VITE_API_BASE ?? '';

const SILENCE_MS = 2200;          // pause that ends an answer
const SHORT_ANSWER_MS = 2000;     // …while there's been less speech than this ("So…", "Let me think"),
const SHORT_SILENCE_MS = 3500;    // a longer pause is allowed
const MIN_SPEECH_MS = 350;        // ignore coughs / clicks
const MAX_ANSWER_MS = 3 * 60 * 1000;
const NUDGE_AFTER_MS = 4 * 60 * 1000;     // no speech for this long → "are you still there?"
const GIVE_UP_AFTER_MS = 5 * 60 * 1000;   // …and then the interview ends
const POLL_MS = 20000;                    // notice if HR ends the interview

// The speech detector (docs/INTERVIEW_V2_PLAN.md C5): Silero VAD, a small speech model run in the browser,
// tells speech from a fan, typing or traffic far better than loudness does. It loads in voice mode once
// the microphone works; until it's ready, or if it can't load, answers end on loudness. Its model, audio
// worklet and WebAssembly are served from /vad/ (vite.config.js). Each 32 ms frame gets a speech
// probability: speech starts above SPEECH_ON and lasts until it drops below SPEECH_OFF (the library's
// own thresholds for this model).
const VAD_BASE = '/vad/';
const VAD_FRAME_MS = 32;                  // 512 samples at 16 kHz
const SPEECH_ON = 0.3;
const SPEECH_OFF = 0.25;
const VAD_STALE_MS = 1500;                // no frames for this long → loudness for the rest of that answer
// Browser speech recognition errors that mean it won't work at all here (no live captions, then).
const CAPTIONS_REFUSED = ['not-allowed', 'service-not-allowed', 'audio-capture', 'language-not-supported'];

// The interviewer's server voice comes sentence by sentence (POST /api/rooms/{room}/speech, one part each).
const PART_TIMEOUT_MS = 10000;            // a part that takes longer is spoken by the browser, with the rest
const PART_CACHE_SIZE = 24;               // parts kept for "Repeat"

const STAGE = { LOADING: 'loading', LOBBY: 'lobby', CONNECTING: 'connecting', LIVE: 'live', ENDED: 'ended', BLOCKED: 'blocked' };
// Sent with the lobby's consent: the recording and the integrity checks the lobby lists (the consent
// agent reads it as a yes; tests/test_integrity.py checks that it still does).
const CONSENT_TEXT = 'Yes, I consent to the recorded interview, to the integrity checks described and to the rules for AI.';
const norm = (t) => (t || '').replace(/\s+/g, ' ').trim().toLowerCase();
// Played in a click so the audio element may play later (browser autoplay rules).
const SILENT_WAV = 'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEARKwAAIhYAQACABAAZGF0YQAAAAA=';

function pickRecorderMime() {
  if (typeof MediaRecorder === 'undefined') return null;
  const options = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
  return options.find(t => MediaRecorder.isTypeSupported?.(t)) || '';
}

function formatClock(totalSeconds) {
  const s = Math.max(0, Math.floor(totalSeconds || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = String(s % 60).padStart(2, '0');
  if (h >= 24) return `${Math.floor(h / 24)}d ${h % 24}h`;
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}

function formatSlot(iso) {
  if (!iso) return '';
  return new Date(iso).toLocaleString(undefined, { weekday: 'long', month: 'long', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' });
}

export default function InterviewRoom({ roomId }) {
  const [stage, setStage] = useState(STAGE.LOADING);
  const [room, setRoom] = useState(null);
  const [blockedMsg, setBlockedMsg] = useState('');
  const [speechCfg, setSpeechCfg] = useState({ server_stt: false });

  // lobby
  const [micState, setMicState] = useState('idle'); // idle | requesting | ready | denied
  const [micLevel, setMicLevel] = useState(0);
  const [consent, setConsent] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [modeChoice, setModeChoice] = useState(null);      // the candidate's own choice of how to answer: voice | typed
  const [speaker, setSpeaker] = useState('idle');          // idle | playing | asked | heard | not_heard
  const [tourOpen, setTourOpen] = useState(false);         // the coding workspace's tour
  const [tourDone, setTourDone] = useState(false);
  const env = useDeviceChecks();

  // live
  const [transcript, setTranscript] = useState([]);
  const [agentState, setAgentState] = useState('idle'); // speaking | thinking | listening | processing | idle
  const [liveCaption, setLiveCaption] = useState('');
  const [notice, setNotice] = useState('');
  // "Need help?": false, or the sheet open with an optional choice picked (RoomHelp.jsx)
  const [help, setHelp] = useState(false);
  const [wrote, setWrote] = useState(() => hasWritten(roomId));   // once they've written, replies are polled
  const [muted, setMuted] = useState(false);
  const [typing, setTyping] = useState(false);
  const [typedAnswer, setTypedAnswer] = useState('');
  const [progress, setProgress] = useState({ q: 0, max: 0 });
  const [stages, setStages] = useState({ current: null, list: [] });   // Talk → Read → Fix → Build → Defend → Close (app/rooms/stages.py)
  const [workspace, setWorkspace] = useState(null);                    // the coding stages' workspace token
  const [readCode, setReadCode] = useState(null);                      // the Read stage's code: {task, files}
  const [codingOver, setCodingOver] = useState(false);                 // its stage ended (full screen no longer asked)
  const [remaining, setRemaining] = useState(null);
  const [connectionLost, setConnectionLost] = useState(false);
  const [endInfo, setEndInfo] = useState(null);

  const streamRef = useRef(null);
  const audioCtxRef = useRef(null);
  const analyserRef = useRef(null);
  const meterRafRef = useRef(null);
  const audioElRef = useRef(null);
  const speakTokenRef = useRef(0);           // bumped to stop the line being spoken
  const partCacheRef = useRef(new Map());    // server-voice parts: text → Promise<Blob | null>
  const recorderRef = useRef(null);
  const recognitionRef = useRef(null);
  const captionsOffRef = useRef(false);     // the browser refused speech recognition: no live captions
  const listenTokenRef = useRef(0);
  const vadTimerRef = useRef(null);
  const sileroRef = useRef(null);       // the speech detector: {status: loading | ready | failed, vad, speaking, at, want, chain}
  const submitRef = useRef(null);       // finishes the current answer early
  const awaitingRef = useRef(false);
  const mutedRef = useRef(false);
  const stageRef = useRef(STAGE.LOADING);
  const endingRef = useRef(false);
  const speechCfgRef = useRef(speechCfg);
  const transcriptEndRef = useRef(null);
  const turnRef = useRef(1);                 // the question number the server is waiting on
  const lastQuestionRef = useRef(null);      // {text, speech?: {parts}} for "Repeat"
  const busyRef = useRef(false);             // an answer is being sent
  const applyStateRef = useRef(null);
  const endForRef = useRef(null);
  const answerModeRef = useRef('voice');
  const pastesRef = useRef([]);              // text pasted into the typed answer being written: [{chars, lines, src, how, text}]
  const ownClipRef = useRef('');             // text copied or cut from the answer box itself
  const typedBoxRef = useRef(null);

  useEffect(() => { stageRef.current = stage; }, [stage]);
  useEffect(() => { mutedRef.current = muted; }, [muted]);
  useEffect(() => { speechCfgRef.current = speechCfg; }, [speechCfg]);
  // Typed answers arranged by the hiring team: the lobby starts in typed mode (the candidate may still speak).
  const typedArranged = Boolean(room?.accommodations?.typed_answers);
  const answerMode = modeChoice || (typedArranged ? 'typed' : 'voice');
  useEffect(() => { answerModeRef.current = answerMode; }, [answerMode]);
  const coding = (room?.stages || []).some(s => s.type === 'fix' || s.type === 'build');
  const reading = (room?.stages || []).some(s => s.type === 'read');
  const inStack = room?.coding_task?.stack ? ` (${room.coding_task.stack})` : '';   // the task's language, told before joining
  useEffect(() => { transcriptEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }); }, [transcript, liveCaption]);

  const SpeechRecognitionCtor = typeof window !== 'undefined' ? (window.SpeechRecognition || window.webkitSpeechRecognition) : null;
  const recorderMime = pickRecorderMime();
  const canUseServerStt = speechCfg.server_stt && recorderMime !== null;
  const voiceSupported = canUseServerStt || Boolean(SpeechRecognitionCtor);

  /* ── room info + join window ───────────────────────────────────────── */
  const loadRoom = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/rooms/${roomId}/public`);
      if (res.status === 404) { setBlockedMsg('This interview link is not valid. Please check the link in your invitation email.'); setStage(STAGE.BLOCKED); return; }
      const data = await res.json();
      setRoom(data);
      const reason = data.join_window?.reason;
      if (['cancelled', 'completed', 'expired'].includes(reason)) {
        setBlockedMsg(data.join_window.message);
        setStage(s => (s === STAGE.LIVE || s === STAGE.ENDED ? s : STAGE.BLOCKED));
      } else {
        setStage(s => (s === STAGE.LOADING ? STAGE.LOBBY : s));
      }
    } catch {
      setBlockedMsg("We couldn't reach the interview server. Check your connection and refresh the page.");
      setStage(s => (s === STAGE.LOADING ? STAGE.BLOCKED : s));
    }
  }, [roomId]);

  useEffect(() => {
    loadRoom();
    fetch(`${API_BASE}/api/speech/config`).then(r => r.json()).then(setSpeechCfg).catch(() => {});
  }, [loadRoom]);

  // Lobby: tick the countdown and re-check the join window
  useEffect(() => {
    if (stage !== STAGE.LOBBY) return undefined;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    const poll = setInterval(loadRoom, 30000);
    return () => { clearInterval(tick); clearInterval(poll); };
  }, [stage, loadRoom]);

  // Live: local countdown between server updates
  useEffect(() => {
    if (stage !== STAGE.LIVE || remaining == null) return undefined;
    const t = setInterval(() => setRemaining(r => (r == null ? r : Math.max(0, r - 1))), 1000);
    return () => clearInterval(t);
  }, [stage, remaining == null]); // eslint-disable-line react-hooks/exhaustive-deps

  /* ── microphone ────────────────────────────────────────────────────── */
  const readLevel = useCallback(() => {
    const analyser = analyserRef.current;
    if (!analyser) return 0;
    const buf = new Float32Array(analyser.fftSize);
    analyser.getFloatTimeDomainData(buf);
    let sum = 0;
    for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
    return Math.sqrt(sum / buf.length);
  }, []);

  const startMeter = useCallback(() => {
    cancelAnimationFrame(meterRafRef.current);
    let last = -1;
    const loop = () => {
      const level = Math.min(1, readLevel() * 8);
      // Only re-render on visible changes (keeps the live room light)
      if (Math.abs(level - last) > 0.02) { last = level; setMicLevel(level); }
      meterRafRef.current = requestAnimationFrame(loop);
    };
    loop();
  }, [readLevel]);

  /** Loads the speech detector on the room's own microphone stream and audio context (once). */
  const loadSilero = useCallback(() => {
    if (sileroRef.current || !streamRef.current || !audioCtxRef.current) return;
    const s = { status: 'loading', vad: null, speaking: false, speechMs: 0, voiceAt: 0, at: 0, want: false, chain: Promise.resolve() };
    sileroRef.current = s;
    // Just the live detector: the package's index also pulls in the full onnxruntime (six times the size).
    import('@ricky0123/vad-web/dist/real-time-vad.js')
      .then(({ MicVAD }) => MicVAD.new({
        model: 'v5',
        baseAssetPath: VAD_BASE,
        onnxWASMBasePath: VAD_BASE,
        ortConfig: (ort) => { ort.env.logLevel = 'error'; ort.env.wasm.numThreads = 1; },
        audioContext: audioCtxRef.current,
        getStream: async () => streamRef.current,
        pauseStream: async () => {},                  // the room keeps its microphone: pausing only stops listening
        resumeStream: async () => streamRef.current,
        startOnLoad: false,
        onFrameProcessed: ({ isSpeech }) => {
          s.at = performance.now();
          s.speaking = isSpeech >= (s.speaking ? SPEECH_OFF : SPEECH_ON);
          if (s.speaking) { s.speechMs += VAD_FRAME_MS; s.voiceAt = s.at; }
        },
      }))
      .then((vad) => {
        if (sileroRef.current !== s) { vad.destroy().catch(() => {}); return; }
        s.vad = vad;
        s.status = 'ready';
      })
      .catch((err) => {
        console.warn('The speech detector could not load; answers end on loudness instead.', err);
        s.status = 'failed';
      });
  }, []);

  /** Starts or pauses the speech detector. Calls run one after another, each applying the latest wish. */
  const runSilero = useCallback((on) => {
    const s = sileroRef.current;
    if (!s) return;
    s.want = on;
    if (s.status !== 'ready') return;
    s.chain = s.chain
      .then(() => (s.want ? s.vad.start() : s.vad.pause()))
      .catch((err) => {
        console.warn('The speech detector stopped working; answers end on loudness instead.', err);
        s.status = 'failed';
      });
  }, []);

  const requestMic = useCallback(async () => {
    setMicState('requesting');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      streamRef.current = stream;
      const Ctx = window.AudioContext || window.webkitAudioContext;
      const ctx = new Ctx();
      await ctx.resume();
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(analyser);
      audioCtxRef.current = ctx;
      analyserRef.current = analyser;
      setMicState('ready');
      startMeter();
      if (answerModeRef.current === 'voice') loadSilero();
    } catch (err) {
      console.warn('Microphone access failed:', err);
      setMicState('denied');
    }
  }, [loadSilero, startMeter]);

  useEffect(() => () => {
    cancelAnimationFrame(meterRafRef.current);
    sileroRef.current?.vad?.destroy().catch(() => {});
    sileroRef.current = null;
    streamRef.current?.getTracks().forEach(t => t.stop());
    audioCtxRef.current?.close().catch(() => {});
    window.speechSynthesis?.cancel();
  }, []);

  /* ── speaking (TTS) ────────────────────────────────────────────────── */
  const speakWithBrowser = useCallback((text) => new Promise(resolve => {
    const synth = window.speechSynthesis;
    if (!synth || !text) { resolve(); return; }
    synth.cancel();
    const voices = synth.getVoices().filter(v => v.lang?.startsWith('en'));
    // Neural voices ("Natural", "Premium", "Enhanced") sound far more human than the compact defaults.
    const score = (v) => (/natural|neural/i.test(v.name) ? 40 : 0) + (/premium/i.test(v.name) ? 35 : 0)
      + (/enhanced/i.test(v.name) ? 25 : 0) + (/^Google/.test(v.name) ? 15 : 0)
      + (/Ava|Zoe|Aria|Jenny|Samantha|Evan|Isha/i.test(v.name) ? 5 : 0) + (v.localService ? 0 : 2);
    const voice = voices.sort((a, b) => score(b) - score(a))[0];
    // Chrome cuts off long utterances, so speak sentence by sentence.
    const parts = text.match(/[^.!?]+[.!?]*/g) || [text];
    let done = false;
    const finish = () => { if (!done) { done = true; clearTimeout(guard); resolve(); } };
    const guard = setTimeout(finish, 4000 + text.split(/\s+/).length * 500);
    parts.forEach((part, i) => {
      const u = new SpeechSynthesisUtterance(part.trim());
      if (voice) u.voice = voice;
      u.rate = 0.96;
      u.pitch = 1.0;
      if (i === parts.length - 1) { u.onend = finish; u.onerror = finish; }
      synth.speak(u);
    });
  }), []);

  /** One part of the interviewer's line in the server voice: a Blob, or null (the browser speaks it). Kept
   *  for "Repeat"; a part that failed is asked for again next time. */
  const fetchPart = useCallback((text) => {
    const cache = partCacheRef.current;
    if (cache.has(text)) return cache.get(text);
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), PART_TIMEOUT_MS);
    const part = fetch(`${API_BASE}/api/rooms/${roomId}/speech`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }), signal: ctrl.signal,
    })
      .then(res => (res.status === 200 ? res.blob() : null))
      .then(blob => (blob?.size ? blob : null))
      .catch(() => null)
      .finally(() => clearTimeout(timer));
    cache.set(text, part);
    part.then(blob => { if (!blob) cache.delete(text); });
    if (cache.size > PART_CACHE_SIZE) cache.delete(cache.keys().next().value);
    return part;
  }, [roomId]);

  /** Plays one clip on the room's audio element: true when it played to the end (or was stopped). */
  const playBlob = useCallback((blob) => new Promise(resolve => {
    const el = audioElRef.current;
    if (!el) { resolve(false); return; }
    const url = URL.createObjectURL(blob);
    let settled = false;
    const done = (ok) => { if (!settled) { settled = true; URL.revokeObjectURL(url); resolve(ok); } };
    el.onended = () => done(true);
    el.onerror = () => done(false);
    el.src = url;
    el.play().catch(() => done(false));
  }), []);

  /** Speaks the interviewer's line: with the server voice part by part when the turn names its parts (the
   *  next part fetched while one plays), else with the browser voice. A part the server voice can't give
   *  is spoken by the browser, with the rest of the line. Resolves when it's done or stopped. */
  const playInterviewer = useCallback(async (turn) => {
    const token = ++speakTokenRef.current;
    const parts = turn?.speech?.parts;
    if (!parts?.length) { await speakWithBrowser(turn?.text); return; }
    let next = fetchPart(parts[0]);
    for (let i = 0; i < parts.length; i++) {
      const blob = await next;
      if (speakTokenRef.current !== token) return;
      if (i + 1 < parts.length && blob) next = fetchPart(parts[i + 1]);
      if (!blob || !(await playBlob(blob))) {
        if (speakTokenRef.current === token) await speakWithBrowser(parts.slice(i).join(' '));
        return;
      }
      if (speakTokenRef.current !== token) return;
    }
  }, [fetchPart, playBlob, speakWithBrowser]);

  // The lobby's speaker check in the interviewer's server voice. Called in the click (which lets the audio
  // element play later), it starts fetching the line, and returns what speaks it after the chime.
  const testVoice = useCallback((text) => {
    const el = audioElRef.current;
    if (el) { el.src = SILENT_WAV; el.play().catch(() => {}); }
    fetchPart(text);
    return () => playInterviewer({ text, speech: { parts: [text] } });
  }, [fetchPart, playInterviewer]);

  const stopSpeaking = useCallback(() => {
    speakTokenRef.current += 1;
    window.speechSynthesis?.cancel();
    const el = audioElRef.current;
    if (el) { el.pause(); el.onended?.(); }
  }, []);

  /* ── listening (STT) ───────────────────────────────────────────────── */
  const stopListening = useCallback(() => {
    listenTokenRef.current += 1;
    clearInterval(vadTimerRef.current);
    runSilero(false);
    submitRef.current = null;
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      recorderRef.current.onstop = null;
      try { recorderRef.current.stop(); } catch { /* ignore */ }
    }
    recorderRef.current = null;
    if (recognitionRef.current) {
      recognitionRef.current.onend = null;
      try { recognitionRef.current.abort(); } catch { /* ignore */ }
      recognitionRef.current = null;
    }
  }, [runSilero]);

  /** POST to the interview session API, retrying network errors and server hiccups. */
  const roomPost = useCallback(async (action, body = {}, { retries = 3 } = {}) => {
    let lastErr = null;
    for (let attempt = 0; attempt <= retries; attempt++) {
      try {
        const res = await fetch(`${API_BASE}/api/rooms/${roomId}/session/${action}`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        });
        const data = await res.json().catch(() => ({}));
        if (res.ok) { setConnectionLost(false); return data; }
        const detail = data?.detail || {};
        const err = new Error(detail.message || (typeof detail === 'string' ? detail : `Request failed (${res.status})`));
        err.status = res.status; err.reason = detail.reason;
        // Retry only server errors and "still processing your last answer"; other errors are final.
        if (res.status < 500 && err.reason !== 'processing') throw err;
        lastErr = err;
      } catch (e) {
        if (e.status && e.status < 500 && e.reason !== 'processing') throw e;
        lastErr = e;
      }
      if (attempt < retries) {
        setConnectionLost(true);
        await new Promise(r => setTimeout(r, Math.min(1500 * 2 ** attempt, 10000)));
      }
    }
    throw lastErr;
  }, [roomId]);

  const submitAnswer = useCallback((text, extra = {}) => {
    const answer = (text || '').trim();
    if (!answer || busyRef.current) return false;
    busyRef.current = true;
    awaitingRef.current = false;
    setLiveCaption('');
    setNotice('');
    setAgentState('thinking');
    setTranscript(prev => [...prev, { speaker: 'candidate', text: answer, mode: extra.mode }]);
    roomPost('answer', { turn: turnRef.current, text: answer, ...extra }, { retries: 4 })
      .then(data => applyStateRef.current?.(data))
      .catch(async (err) => {
        if (err.status === 409 && err.reason === 'bad_turn') {
          // Out of sync (e.g. answered from another tab): reload the server's state.
          try { applyStateRef.current?.(await roomPost('start', { consented: true })); return; } catch { /* fall through */ }
        }
        setBlockedMsg('We lost the connection while sending your answer. Refresh this page to continue — your progress is saved.');
        setStage(STAGE.BLOCKED);
      })
      .finally(() => { busyRef.current = false; });
    return true;
  }, [roomPost]);

  const startListening = useCallback(() => {
    stopListening();
    if (!awaitingRef.current || mutedRef.current || stageRef.current !== STAGE.LIVE) return;
    const token = listenTokenRef.current;
    const stream = streamRef.current;
    setAgentState('listening');
    setLiveCaption('');

    // Browser recognition: live captions (and the transcript itself when there is no server STT)
    let browserText = '';
    let lastResultAt = 0;
    if (SpeechRecognitionCtor && !captionsOffRef.current) {
      try {
        const rec = new SpeechRecognitionCtor();
        rec.continuous = true;
        rec.interimResults = true;
        rec.lang = 'en-US';
        rec.onresult = (event) => {
          let finalText = '';
          let interim = '';
          for (let i = 0; i < event.results.length; i++) {
            const r = event.results[i];
            if (r.isFinal) finalText += `${r[0].transcript} `; else interim += r[0].transcript;
          }
          browserText = finalText.trim();
          lastResultAt = performance.now();
          if (listenTokenRef.current === token) setLiveCaption(`${finalText}${interim}`.trim());
        };
        // Refused (no permission, no speech service): no captions for the rest of the interview. Otherwise it
        // restarts when it stops, at most once a second: a recognizer that fails at once would otherwise spin.
        let recStartedAt = 0;
        const begin = () => {
          if (listenTokenRef.current !== token || recognitionRef.current !== rec || captionsOffRef.current) return;
          recStartedAt = performance.now();
          try { rec.start(); } catch { /* already started */ }
        };
        rec.onerror = (e) => {
          if (!CAPTIONS_REFUSED.includes(e.error)) return;
          captionsOffRef.current = true;
          console.warn(`Browser speech recognition is unavailable (${e.error}), so there are no live captions.`);
        };
        rec.onend = () => {
          if (listenTokenRef.current === token) setTimeout(begin, Math.max(0, recStartedAt + 1000 - performance.now()));
        };
        recognitionRef.current = rec;
        begin();
      } catch (e) { console.warn('SpeechRecognition unavailable:', e); }
    }

    const useServer = speechCfgRef.current.server_stt && recorderMime !== null && stream;
    let chunks = [];
    let recorder = null;
    if (useServer) {
      try {
        recorder = recorderMime ? new MediaRecorder(stream, { mimeType: recorderMime }) : new MediaRecorder(stream);
        recorder.ondataavailable = e => { if (e.data?.size) chunks.push(e.data); };
        recorder.start(250);
        recorderRef.current = recorder;
      } catch (e) {
        console.warn('MediaRecorder failed, using browser STT only:', e);
        recorder = null;
      }
    }

    // Voice-activity detection: the answer ends after a pause (SILENCE_MS, longer while it has barely begun).
    // Speech is told by the speech model once it's loaded (it counts its own frames, so the count holds even
    // when a background tab slows the timer down), or else by loudness against the room's noise floor.
    const startedAt = performance.now();
    const model = sileroRef.current?.status === 'ready' ? sileroRef.current : null;
    let detector = model ? 'model' : 'loudness';
    if (model) { Object.assign(model, { speaking: false, speechMs: 0, voiceAt: 0, at: 0 }); runSilero(true); }
    else if (answerModeRef.current === 'voice') loadSilero();     // not loaded yet: ready for a later answer
    let speechMs = 0;
    let lastVoiceAt = 0;
    let lastTickAt = startedAt;
    let noiseFloor = 0.01;
    let finished = false;
    let nudged = false;

    const finish = async () => {
      if (finished || listenTokenRef.current !== token) return;
      finished = true;
      clearInterval(vadTimerRef.current);
      runSilero(false);
      if (recognitionRef.current) {
        recognitionRef.current.onend = null;
        try { recognitionRef.current.stop(); } catch { /* ignore */ }
        recognitionRef.current = null;          // stopped: no restart (its last results still arrive)
      }

      if (!recorder) {
        // Browser-only STT: give the recognizer a moment to finalize
        await new Promise(r => setTimeout(r, 400));
        if (listenTokenRef.current !== token) return;
        const text = browserText || '';
        if (!submitAnswer(text)) {
          setNotice("Sorry, I didn't catch that. Please answer again.");
          awaitingRef.current = true;
          setTimeout(() => startListening(), 600);
        }
        return;
      }

      setAgentState('processing');
      const blob = await new Promise(resolve => {
        recorder.onstop = () => resolve(new Blob(chunks, { type: recorder.mimeType || recorderMime || 'audio/webm' }));
        try { recorder.stop(); } catch { resolve(new Blob(chunks, { type: recorderMime || 'audio/webm' })); }
      });
      recorderRef.current = null;
      if (listenTokenRef.current !== token) return;

      let text = '';
      try {
        const res = await fetch(`${API_BASE}/api/speech/transcribe`, {
          method: 'POST',
          headers: { 'Content-Type': blob.type || 'audio/webm' },
          body: blob,
        });
        if (res.ok) text = (await res.json()).text || '';
      } catch (e) { console.warn('Transcription request failed:', e); }
      if (listenTokenRef.current !== token) return;
      if (!text) text = browserText; // fall back to the browser's transcript
      if (!submitAnswer(text)) {
        setNotice("Sorry, I didn't catch that. Please answer again.");
        awaitingRef.current = true;
        setTimeout(() => startListening(), 600);
      }
    };
    submitRef.current = finish;

    clearInterval(vadTimerRef.current);
    vadTimerRef.current = setInterval(() => {
      if (listenTokenRef.current !== token) { clearInterval(vadTimerRef.current); return; }
      const t = performance.now();
      const step = Math.min(1000, t - lastTickAt);    // the time since the last look (more than 50 ms in a background tab)
      lastTickAt = t;
      const level = readLevel();
      const threshold = Math.max(0.012, noiseFloor * 2.5);
      if (detector === 'model' && t - (model.at || startedAt) > VAD_STALE_MS) {
        detector = 'loudness';
        console.warn('The speech detector went quiet; this answer ends on loudness instead.');
      }
      if (detector === 'model') {
        speechMs = model.speechMs;
        lastVoiceAt = Math.max(lastVoiceAt, model.voiceAt);
      } else if (level > threshold) {
        speechMs += step;
        lastVoiceAt = t;
      }
      if (level <= threshold) noiseFloor = noiseFloor * 0.97 + level * 0.03;
      // browser captions also count as voice activity
      if (lastResultAt > lastVoiceAt) lastVoiceAt = lastResultAt;
      const heardSpeech = speechMs >= MIN_SPEECH_MS || browserText.length > 0;
      const pause = speechMs < SHORT_ANSWER_MS ? SHORT_SILENCE_MS : SILENCE_MS;
      if (heardSpeech && lastVoiceAt && t - lastVoiceAt > pause) finish();
      else if (heardSpeech && t - startedAt > MAX_ANSWER_MS) finish();
      else if (!heardSpeech && !nudged && t - startedAt > NUDGE_AFTER_MS) {
        nudged = true;
        setNotice("Are you still there? Take your time — answer whenever you're ready.");
      } else if (!heardSpeech && t - startedAt > GIVE_UP_AFTER_MS) {
        clearInterval(vadTimerRef.current);
        endForRef.current?.('no_response');
      }
    }, 50);
  }, [SpeechRecognitionCtor, loadSilero, readLevel, recorderMime, runSilero, stopListening, submitAnswer]);

  /* ── server state ──────────────────────────────────────────────────── */
  const finishInterview = useCallback(async (data = {}) => {
    if (endingRef.current) return;
    endingRef.current = true;
    awaitingRef.current = false;
    stopListening();
    if (data.transcript) setTranscript(data.transcript.map(t => ({ speaker: t.speaker, text: t.text, mode: t.mode })));
    setEndInfo({ questions_answered: data.questions_answered, reason: data.reason });
    if (data.closing?.text) {
      setAgentState('speaking');
      await playInterviewer(data.closing);
    }
    setStage(STAGE.ENDED);
    // Score the interview now (keepalive lets it finish even if the tab is closed).
    fetch(`${API_BASE}/api/rooms/${roomId}/session/evaluate`, { method: 'POST', keepalive: true }).catch(() => {});
  }, [playInterviewer, roomId, stopListening]);

  const applyState = useCallback(async (data) => {
    if (!data) return;
    if (data.status === 'ended') { await finishInterview(data); return; }
    if (data.status !== 'active') return;
    setStage(STAGE.LIVE);
    turnRef.current = data.turn;
    lastQuestionRef.current = data.question;
    setTranscript((data.transcript || []).map(t => ({ speaker: t.speaker, text: t.text, mode: t.mode })));
    setProgress({ q: data.progress?.q || data.turn, max: data.progress?.max || 0 });
    setStages({ current: data.stage || null, list: data.stages || [] });
    if (data.remaining_seconds != null) setRemaining(data.remaining_seconds);
    if (data.resumed) setNotice('Welcome back — picking up where we left off.');
    const coding = (data.stage?.type === 'fix' || data.stage?.type === 'build') && data.workspace?.token;
    const read = data.stage?.type === 'read' ? data.read || null : null;
    setReadCode(prev => (read && prev?.task?.id === read.task?.id ? prev : read));
    stopListening();
    if (coding) {
      // The coding stage: no voice answers. The intro is spoken once, then the workspace takes over.
      awaitingRef.current = false;
      if (!data.resumed) { setAgentState('speaking'); await playInterviewer(data.question || {}); }
      setAgentState('idle');
      setCodingOver(false);
      setWorkspace(data.workspace.token);
      return;
    }
    setWorkspace(null);
    awaitingRef.current = true;
    setAgentState('speaking');
    await playInterviewer(data.question || {});
    if (stageRef.current !== STAGE.LIVE || endingRef.current) return;
    if (answerModeRef.current === 'typed') { setAgentState('idle'); typedBoxRef.current?.focus(); return; }
    if (!mutedRef.current) startListening(); else setAgentState('idle');
  }, [finishInterview, playInterviewer, startListening, stopListening]);
  applyStateRef.current = applyState;

  // After the coding stages end (all done, time up or "I'm done"): back to the interviewer.
  const workspaceClient = useMemo(() => (workspace ? interviewClient(roomId, workspace) : null), [roomId, workspace]);
  // Fix gives way to Build inside the workspace, without a new turn: keep the header's stages current.
  const onWorkStage = useCallback((type) => setStages(st => {
    const i = st.list.findIndex(s => s.type === type);
    if (i < 0 || st.list[i].status === 'active') return st;
    const list = st.list.map((s, k) => (k < i && s.status === 'active' ? { ...s, status: 'done' } : k === i ? { ...s, status: 'active' } : s));
    return { current: list[i], list };
  }), []);
  // The integrity monitor: leaving the page or the window and a second screen, for the whole interview.
  const recordIntegrity = useIntegrity(roomId, { live: stage === STAGE.LIVE });
  const continueAfterCoding = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/rooms/${roomId}/session/continue`, { method: 'POST' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail?.message || 'We couldn’t continue the interview. Refresh the page.');
      await applyStateRef.current?.(data);
    } catch (err) { setNotice(err.message); }
  }, [roomId]);

  const endFor = useCallback(async (reason) => {
    if (endingRef.current) return;
    stopListening();
    stopSpeaking();
    awaitingRef.current = false;
    setAgentState('thinking');
    try {
      await finishInterview(await roomPost('end', { reason }, { retries: 2 }));
    } catch {
      endingRef.current = true;
      setStage(STAGE.ENDED);
    }
  }, [finishInterview, roomPost, stopListening, stopSpeaking]);
  endForRef.current = endFor;

  const agentStateRef = useRef(agentState);
  useEffect(() => { agentStateRef.current = agentState; }, [agentState]);

  // Time's up on the clock → wrap up.
  useEffect(() => {
    if (stage === STAGE.LIVE && remaining === 0 && !busyRef.current) endForRef.current?.('time_up');
  }, [stage, remaining]);

  // Notice if the hiring team ends the interview while the candidate is still in it.
  useEffect(() => {
    if (stage !== STAGE.LIVE) return undefined;
    const t = setInterval(async () => {
      try {
        const res = await fetch(`${API_BASE}/api/rooms/${roomId}/public`);
        if (!res.ok) return;
        const info = await res.json();
        const reason = info.join_window?.reason;
        if (!endingRef.current && !busyRef.current && (reason === 'completed' || reason === 'cancelled')) {
          setNotice('The hiring team has ended this interview. Thank you for your time.');
          finishInterview({ reason: 'ended_by_hiring_team' });
        }
      } catch { /* offline: the next answer will retry */ }
    }, POLL_MS);
    return () => clearInterval(t);
  }, [stage, roomId, finishInterview]);

  const handleJoin = async () => {
    // Unlock audio playback with this click (browser autoplay rules)
    try {
      await audioCtxRef.current?.resume();
      const el = audioElRef.current;
      if (el) { el.src = SILENT_WAV; await el.play().catch(() => {}); }
      window.speechSynthesis?.getVoices();
    } catch { /* ignore */ }
    if (answerMode === 'voice') loadSilero();      // chosen spoken answers after the microphone check
    setStage(STAGE.CONNECTING);
    const preflight = {
      mic: micState === 'ready' ? 'ok' : micState === 'denied' ? 'denied' : navigator.mediaDevices?.getUserMedia ? 'not_checked' : 'unsupported',
      speaker: speaker === 'heard' || speaker === 'not_heard' ? speaker : 'not_checked',
      voice: voiceSupported ? 'supported' : 'unsupported',
      screens: env.extended === true ? 'extended' : env.extended === false ? 'one' : 'unknown',
      fullscreen: coding ? (env.fullscreen ? 'supported' : 'unsupported') : 'not_needed',
      window: coding ? (env.width >= MIN_CODING_WIDTH ? 'ok' : 'small') : 'not_needed',
      tour: coding ? (tourDone ? 'done' : 'skipped') : 'not_offered',
      browser: browserName(),
    };
    try {
      const data = await roomPost('start', { consented: true, text: CONSENT_TEXT, preflight, answer_mode: answerMode }, { retries: 2 });
      if (data.status === 'ended' && data.reason === 'consent_denied') {
        setBlockedMsg('Consent is required to take this interview.');
        setStage(STAGE.BLOCKED);
        return;
      }
      if (data.status === 'ended') { endingRef.current = true; setEndInfo(data); setStage(STAGE.ENDED); return; }
      await applyState(data);
    } catch (err) {
      setBlockedMsg(err.message || "We couldn't start the interview. Check your connection and try again.");
      if (err.reason === 'too_early') { setStage(STAGE.LOBBY); loadRoom(); } else setStage(STAGE.BLOCKED);
    }
  };

  const handleLeave = () => {
    if (!window.confirm('End the interview now? Your answers so far will be submitted.')) return;
    endFor('candidate_ended');
  };

  const repeatQuestion = () => {
    if (!lastQuestionRef.current || !awaitingRef.current) return;
    stopListening();
    setAgentState('speaking');
    playInterviewer(lastQuestionRef.current).then(() => {
      if (awaitingRef.current && stageRef.current === STAGE.LIVE && !mutedRef.current) startListening();
    });
  };

  const toggleMute = () => {
    setMuted(m => {
      const next = !m;
      mutedRef.current = next;
      if (next) { stopListening(); setAgentState(s => (s === 'listening' ? 'idle' : s)); }
      else if (awaitingRef.current && agentStateRef.current !== 'speaking') startListening();
      return next;
    });
  };

  // Text pasted or dropped into the typed answer: its size, and whether it came from this interview (the
  // questions, their earlier answers, or the box itself). Only pastes still in the answer when it's sent count.
  const notePaste = (text, how) => {
    if (!text) return;
    const t = norm(text);
    const own = norm(ownClipRef.current).includes(t) || transcript.some(x => norm(x.text).includes(t));
    pastesRef.current.push({ chars: text.length, lines: text.split('\n').length, src: own ? 'interview' : 'outside', how, text: t });
  };
  const handleTypedSubmit = (e) => {
    e?.preventDefault();
    if (!awaitingRef.current) return;
    stopListening();
    const answer = norm(typedAnswer);
    const pastes = pastesRef.current
      .filter(p => answer.includes(p.text.slice(0, 40)) || answer.includes(p.text.slice(-40)))
      .map(({ text, ...p }) => p);       // eslint-disable-line no-unused-vars
    if (submitAnswer(typedAnswer, { mode: 'typed', pastes })) {
      setTypedAnswer(''); pastesRef.current = []; ownClipRef.current = '';
      if (answerModeRef.current !== 'typed') setTyping(false);
    }
  };
  const switchToVoice = () => {
    setTyping(false);
    setModeChoice('voice');
    answerModeRef.current = 'voice';
    if (awaitingRef.current && !mutedRef.current && agentStateRef.current !== 'speaking') startListening();
  };

  /* ── render helpers ────────────────────────────────────────────────── */
  const jw = room?.join_window || {};
  const opensAt = jw.opens_at ? new Date(jw.opens_at).getTime() : null;
  const tooEarly = jw.reason === 'too_early' && opensAt && opensAt > now;
  const roomOpen = jw.can_join || (jw.reason === 'too_early' && opensAt && opensAt <= now);
  const typedMode = answerMode === 'typed';
  const voiceReady = micState === 'ready' && voiceSupported;
  const canJoin = roomOpen && consent && (typedMode || voiceReady);
  const joinHint = !consent ? 'Tick the consent box above to join.'
    : !typedMode && !voiceReady ? (micState === 'denied' || !voiceSupported ? 'Allow your microphone, or type your answers instead.' : 'Allow your microphone above to join.') : '';
  const chooseTyped = () => setModeChoice('typed');
  const step = (n) => `Step ${n}`;

  const STATUS_COPY = {
    speaking: { label: 'Interviewer is speaking…', color: 'text-sky-600' },
    thinking: { label: 'Interviewer is thinking…', color: 'text-cream/60' },
    listening: { label: muted ? 'Microphone muted' : 'Listening — answer out loud, then pause', color: 'text-brand-400' },
    processing: { label: 'Got it — transcribing your answer…', color: 'text-cream/60' },
    idle: { label: answerMode === 'typed' || typing ? 'Type your answer, then send it' : muted ? 'Microphone muted' : '', color: 'text-cream/60' },
  };
  const status = STATUS_COPY[agentState] || STATUS_COPY.idle;

  const lastQuestion = [...transcript].reverse().find(t => t.speaker === 'interviewer')?.text || '';
  const answered = transcript.filter(t => t.speaker === 'candidate').length;
  const firstName = room?.candidate_name?.split(' ')[0] || 'there';

  // The answer controls and the transcript: beside the voice ring in conversation, beside the code in Read.
  const answerControls = typedMode || typing ? (
      <form onSubmit={handleTypedSubmit} className="border border-white/15 bg-ink-2/80 backdrop-blur">
        <label htmlFor="typed-answer" className="sr-only">Your answer</label>
        <textarea id="typed-answer" ref={typedBoxRef} autoFocus={typing} rows={typedMode ? 5 : 3} value={typedAnswer}
          onChange={e => setTypedAnswer(e.target.value)}
          onPaste={e => notePaste(e.clipboardData?.getData('text/plain'), 'paste')}
          onDrop={e => notePaste(e.dataTransfer?.getData('text/plain'), 'drop')}
          onCopy={() => { ownClipRef.current = window.getSelection()?.toString() || ''; }}
          onCut={() => { ownClipRef.current = window.getSelection()?.toString() || ''; }}
          onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) handleTypedSubmit(e); }}
          placeholder="Type your answer here" className="block w-full resize-y min-h-[84px] max-h-[40vh] bg-transparent px-4 py-3 text-body leading-relaxed text-cream placeholder:text-cream/60 focus:outline-none" />
        <div className="flex flex-wrap items-center gap-2 border-t border-white/[0.08] p-2">
          <button type="button" onClick={repeatQuestion} disabled={agentState === 'thinking' || agentState === 'processing'}
            className="h-9 px-3 inline-flex items-center gap-1.5 text-ui font-medium text-cream/80 hover:text-cream disabled:opacity-30"><RotateCcw size={13} /> Repeat</button>
          {(typing || voiceReady) && (
            <button type="button" onClick={switchToVoice} disabled={!voiceReady}
              className="h-9 px-3 inline-flex items-center gap-1.5 text-ui font-medium text-cream/80 hover:text-cream disabled:opacity-30"><Mic size={13} /> Voice</button>
          )}
          <span className="ml-auto hidden sm:inline text-caption text-cream/60">⌘ or Ctrl + Enter</span>
          <button type="submit" disabled={!typedAnswer.trim() || agentState === 'thinking' || agentState === 'processing'}
            className="h-9 px-4 bg-brand-500 hover:bg-brand-400 text-ink text-ui font-medium disabled:opacity-35 inline-flex items-center gap-1.5"><Send size={13} /> Send answer</button>
        </div>
      </form>
    ) : (
      <div className="flex flex-wrap items-stretch justify-center border border-white/[0.1] bg-ink-2/70 backdrop-blur divide-x divide-white/[0.08]">
        <DockButton onClick={toggleMute} active={muted} tone={muted ? 'rose' : undefined} icon={muted ? MicOff : Mic}>{muted ? 'Unmute' : 'Mute'}</DockButton>
        <DockButton primary disabled={agentState !== 'listening' || muted} onClick={() => submitRef.current?.()} icon={CheckCircle}>I'm done answering</DockButton>
        <DockButton disabled={agentState === 'thinking' || agentState === 'processing' || !awaitingRef.current} onClick={repeatQuestion} icon={RotateCcw}>Repeat</DockButton>
        <DockButton onClick={() => { stopListening(); setAgentState(st => (st === 'listening' ? 'idle' : st)); setTyping(true); }} icon={Keyboard}>Type</DockButton>
      </div>
    );
  const transcriptPanel = (
    <>
      <div className="eyebrow flex items-center justify-between px-6 h-12 border-b border-white/[0.07] text-cream/60">
        <span>Transcript</span><span className="normal-case font-normal tracking-normal font-sans text-caption">{answered} answered</span>
      </div>
      <ol className="flex-1 overflow-y-auto px-6 py-5 space-y-5" aria-live="polite">
        {transcript.map((turn, i) => (
          <li key={i} className="animate-fade-in">
            <p className={`text-caption font-medium ${turn.speaker === 'candidate' ? 'text-brand-400' : 'text-signal-300'}`}>{turn.speaker === 'candidate' ? `You${turn.mode === 'typed' ? ' · typed' : ''}` : 'Interviewer'}</p>
            <p className={`mt-1.5 text-ui leading-relaxed ${turn.speaker === 'candidate' ? 'text-cream/80' : 'text-cream'}`}>{turn.text}</p>
          </li>
        ))}
        <div ref={transcriptEndRef} />
      </ol>
    </>
  );

  return (
    <div className="relative min-h-screen bg-ink text-cream flex flex-col overflow-hidden grain">
      <div className="absolute inset-0 bg-grid-ink pointer-events-none" />
      <audio ref={audioElRef} className="hidden" />

      <header className="relative z-10 flex items-center justify-between gap-3 px-4 sm:px-8 h-16 border-b border-white/[0.07]">
        <div className="flex items-center gap-3 min-w-0">
          <BrandMark size={26} />
          <span className="font-display text-title font-medium">TalentOps</span>
          {room?.role_title && <span className="hidden sm:inline text-caption text-cream/60 truncate">/ Interview / {room.role_title}</span>}
        </div>
        {stage === STAGE.LIVE ? (
          <div className="flex items-center gap-3 sm:gap-5">
            {stages.list.length > 1 && (
              <ol className="hidden lg:flex items-center gap-2 text-caption font-medium" aria-label="Interview stages">
                {stages.list.map((s, i) => (
                  <li key={s.id} aria-current={s.status === 'active' ? 'step' : undefined}
                    className={`flex items-center gap-2 ${s.status === 'active' ? 'text-cream' : s.status === 'done' ? 'text-cream/60' : 'text-cream/60'}`}>
                    {i > 0 && <span aria-hidden="true" className="text-cream/60">/</span>}
                    {s.status === 'active' && <span aria-hidden="true" className="w-1.5 h-1.5 rounded-full bg-brand-500" />}
                    {s.candidate_label}
                  </li>
                ))}
              </ol>
            )}
            {stages.current?.type === 'fix' || stages.current?.type === 'build' ? (
              <span className="eyebrow hidden md:inline text-signal-300">Coding exercise</span>
            ) : stages.current?.type === 'close' ? (
              <span className="eyebrow hidden md:inline text-signal-300">Ask us anything</span>
            ) : progress.max > 0 && (
              <div className="hidden md:flex items-center gap-3">
                <span className="text-caption text-cream/60">{stages.current?.type === 'defend' ? 'About your work · ' : stages.current?.type === 'read' ? 'The code · ' : 'Question '}{Math.max(progress.q, 1)} of {progress.max}</span>
                <span className="flex gap-1">{Array.from({ length: progress.max }, (_, i) => <span key={i} className={`h-1 w-5 ${i < Math.max(progress.q, 1) ? 'bg-brand-500' : 'bg-white/12'}`} />)}</span>
              </div>
            )}
            {remaining != null && <span className="font-mono text-caption tabular-nums text-cream/80 flex items-center gap-1.5"><Clock size={12} className="text-cream/60" />{formatClock(remaining)}</span>}
            <HelpButton compact onClick={() => setHelp({})} />
            <button type="button" onClick={handleLeave} className="h-8 px-3 inline-flex items-center gap-1.5 border border-rose-400/40 text-rose-300 hover:bg-rose-500 hover:text-white hover:border-rose-500 text-caption font-medium transition-colors">
              <PhoneOff size={13} /> End
            </button>
          </div>
        ) : (
          <div className="flex items-center gap-4">
            {(stage === STAGE.LOBBY || stage === STAGE.ENDED) && <HelpButton onClick={() => setHelp({})} />}
            <span className="hidden sm:inline text-caption text-cream/60">Secure room · {roomId.slice(0, 8)}</span>
          </div>
        )}
      </header>

      <TeamReplyBanner roomId={roomId} active={wrote} />
      {help && (
        <HelpSheet pick={help.pick || null} onClose={() => setHelp(false)} roomId={roomId}
          phase={stage === STAGE.ENDED ? 'ended' : stage === STAGE.LIVE || stage === STAGE.CONNECTING ? 'live' : 'lobby'}
          hasCoding={coding} turn={progress.q} answerMode={answerMode} onSent={() => setWrote(true)} />
      )}

      <main className="relative z-10 flex-1 flex flex-col">
        {stage === STAGE.LOADING && <div className="m-auto flex items-center gap-3"><span className="flex gap-1">{[0, 1, 2].map(i => <span key={i} className="w-1.5 h-1.5 bg-cream animate-blink" style={{ animationDelay: `${i * 0.2}s` }} />)}</span><span className="eyebrow text-cream/60">Opening your room</span></div>}

        {stage === STAGE.BLOCKED && (
          <div className="m-auto max-w-md w-full px-6 text-center animate-fade-up">
            <XCircle size={36} strokeWidth={1.5} className="mx-auto text-rose-400" />
            <p className="eyebrow mt-6 text-cream/60">Room unavailable</p>
            <h1 className="display text-page-lg mt-3">We can't open this interview.</h1>
            <p className="mt-4 text-body text-cream/60">{blockedMsg}</p>
            <a href="/contact?topic=interview" className="mt-8 inline-flex items-center gap-1.5 text-ui font-medium text-cream/80 hover:text-cream">Contact the hiring team <ArrowRight size={13} /></a>
          </div>
        )}

        {stage === STAGE.LOBBY && room && (
          <div className="flex-1 grid lg:grid-cols-[1.1fr_1fr] max-w-[1320px] w-full mx-auto">
            <section className="px-6 sm:px-10 py-12 lg:py-20 flex flex-col justify-between gap-12 lg:border-r border-white/[0.07]">
              <div className="animate-fade-up">
                <p className="eyebrow text-signal-300">Interview room / Lobby</p>
                <h1 className="display text-display-s sm:text-display-m mt-6">Hi {firstName}.<br /><span className="text-cream/60">Ready when you are.</span></h1>
                <p className="mt-6 max-w-md text-title leading-relaxed text-cream/60">This is {typedMode ? 'an' : 'a spoken'} interview for the <span className="text-cream">{room.role_title}</span> role. An AI interviewer asks each question out loud and shows it on screen, and you {typedMode ? 'type your answer' : 'answer by speaking'}. Take your time; there are no trick questions.{reading && coding ? ` You’ll also read some code${inStack} and talk it through, then do a short coding exercise in the browser, so use a laptop or desktop.`
                  : coding ? ` Part of it is a short coding exercise${inStack} in the browser, so use a laptop or desktop.` : reading ? ` Part of it is reading some code${inStack} and talking it through, so use a laptop or desktop.` : ''}{(room.stages || []).some(s => s.type === 'defend') && ' Afterwards, the interviewer asks a few questions about your own work on it.'}{(room.stages || []).some(s => s.type === 'close') && ' At the end, there\'s time for your own questions about the role.'}</p>
              </div>
              <div className="animate-fade-up" style={{ animationDelay: '100ms' }}>
                <dl className="grid grid-cols-2 sm:grid-cols-3 border-t border-white/[0.08]">
                  {[['When', room.slot_iso ? formatSlot(room.slot_iso) : 'Any time'],
                    ['Length', `About ${room.length_minutes || room.duration_minutes} min${room.accommodations?.extra_time ? ', with extra time' : ''}`],
                    ['Format', typedMode ? 'Typed answers, in browser' : 'Voice, in browser']].map(([k, v]) => (
                    <div key={k} className="pt-4 pr-4 pb-2">
                      <dt className="eyebrow text-cream/60">{k}</dt>
                      <dd className="mt-1.5 text-ui text-cream">{v}</dd>
                    </div>
                  ))}
                </dl>
                <div className="mt-5"><Adjustments labels={room.accommodations?.labels} onAsk={() => setHelp({ pick: 'adjustment' })} /></div>
              </div>
            </section>

            <section className="px-6 sm:px-10 py-12 lg:py-20 flex flex-col gap-8 animate-fade-up" style={{ animationDelay: '160ms' }}>
              {tooEarly && (
                <div className="border border-signal-400/30 bg-signal-500/[0.06] px-5 py-4 flex items-end justify-between gap-4">
                  <div>
                    <p className="eyebrow text-signal-300">Room opens in</p>
                    <p className="font-mono text-page-lg tabular-nums leading-none mt-2">{formatClock((opensAt - now) / 1000)}</p>
                  </div>
                  <p className="text-caption text-cream/60 max-w-[180px] text-right">Run the checks below while you wait.</p>
                </div>
              )}

              <div>
                <p className="text-caption font-medium text-cream/60 flex items-center justify-between">
                  <span>{step(1)} · Check your setup</span>
                  {(typedMode || voiceReady) && <span className="text-emerald-400 flex items-center gap-1.5"><span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />{typedMode ? 'Typed answers' : 'Microphone ready'}</span>}
                </p>
                {typedMode ? (
                  <div className="mt-3 border border-white/10 px-4 py-3 flex flex-wrap items-center gap-3">
                    <Keyboard size={15} className="text-brand-400 shrink-0" />
                    <span className="flex-1 min-w-[200px] text-ui leading-relaxed text-cream/80">
                      {typedArranged
                        ? 'You’ll type your answers, as arranged with the hiring team. No microphone needed.'
                        : 'You’ll type your answers. The hiring team sees that your microphone couldn’t be used; typed answers are rated like spoken ones.'}
                    </span>
                    {voiceSupported && (
                      <button type="button" onClick={() => setModeChoice('voice')}
                        className="text-ui font-medium text-cream/60 hover:text-cream underline-offset-2 hover:underline">Answer by voice instead</button>
                    )}
                  </div>
                ) : micState !== 'ready' ? (
                  <button type="button" onClick={requestMic} disabled={micState === 'requesting'} className="mt-3 w-full h-14 border border-white/15 hover:border-cream/50 hover:bg-white/[0.03] flex items-center justify-center gap-2.5 text-ui transition-colors disabled:opacity-50">
                    {micState === 'requesting' ? <Loader2 size={15} className="animate-spin" /> : <Mic size={15} />} Allow microphone access
                  </button>
                ) : (
                  <div className="mt-3 h-14 border border-white/10 px-4 flex items-center gap-4">
                    <Mic size={15} className="text-brand-400 shrink-0" />
                    <div className="flex-1 flex items-end gap-[3px] h-6" aria-label="Microphone level">
                      {Array.from({ length: 32 }, (_, i) => {
                        const on = i / 32 < micLevel;
                        return <span key={i} className={`flex-1 transition-colors duration-75 ${on ? (i > 26 ? 'bg-brand-400' : 'bg-cream') : 'bg-white/10'}`} style={{ height: `${30 + Math.abs(Math.sin(i * 1.7)) * 70}%` }} />;
                      })}
                    </div>
                    <span className="eyebrow text-cream/60 whitespace-nowrap">Say hello</span>
                  </div>
                )}
                {!typedMode && micState === 'denied' && <p className="mt-2 text-ui text-rose-300">Microphone access was blocked. Allow it from your browser's address bar, then try again.</p>}
                {!typedMode && (micState === 'denied' || !voiceSupported) && (
                  <button type="button" onClick={chooseTyped} className="mt-2 inline-flex items-center gap-1.5 text-ui text-cream/80 hover:text-cream underline underline-offset-2">
                    <Keyboard size={13} /> Can’t use a microphone? Type your answers instead
                  </button>
                )}
                <SpeakerCheck state={speaker} onChange={setSpeaker} voice={speechCfg.server_tts ? testVoice : undefined} />
                <BrowserChecks env={env} coding={coding} typed={typedMode} voiceSupported={voiceSupported} browser={browserName()} />
              </div>

              {coding && (
                <div>
                  <p className="text-caption font-medium text-cream/60 flex items-center justify-between">
                    <span>{step(2)} · Workspace tour, about a minute</span>
                    {tourDone && <span className="text-emerald-400 flex items-center gap-1.5"><span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />Done</span>}
                  </p>
                  <div className="mt-3 border border-white/10 px-4 py-3 flex flex-wrap items-center gap-3">
                    <span className="flex-1 min-w-[200px] text-ui leading-relaxed text-cream/80">
                      {tourDone ? `You’ve seen the coding workspace: the tickets${room.ai_rules?.build || (room.stages || []).some(s => s.type === 'build') ? ', the feature' : ''}, the editor, the tests and how to submit.`
                        : `See the coding workspace before the interview: the tickets${(room.stages || []).some(s => s.type === 'build') ? ', the feature' : ''}, the editor, the tests and how to submit.`}
                    </span>
                    <button type="button" onClick={() => setTourOpen(true)}
                      className="h-9 px-4 border border-white/15 hover:border-cream/50 text-ui font-medium text-cream/80 hover:text-cream">
                      {tourDone ? 'See it again' : 'Take the tour'}
                    </button>
                  </div>
                </div>
              )}

              <div>
                <p className="text-caption font-medium text-cream/60">{step(coding ? 3 : 2)} · Consent and rules</p>
                <IntegrityNotice coding={coding} />
                <AiRules rules={room.ai_rules} coding={coding} reading={reading} />
                <label className="mt-3 flex items-start gap-3 border border-white/10 hover:border-white/20 p-4 text-ui leading-relaxed cursor-pointer select-none transition-colors">
                  <input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} className="mt-[3px] w-4 h-4 shrink-0" />
                  <span className="text-cream/80">I agree that this interview will be recorded and transcribed, and that my answers will be assessed by an AI system and reviewed by the hiring team. Members of the hiring team may follow the interview live{coding ? ', including your code as you write it,' : ''} and suggest topics to the interviewer. I've read what this page notes and the rules for AI, above.</span>
                </label>
              </div>

              <div>
                <p className="text-caption font-medium text-cream/60">{step(coding ? 4 : 3)} · Join</p>
                <button type="button" id="btn-join-room" onClick={handleJoin} disabled={!canJoin} className="cta mt-3 w-full disabled:opacity-35 disabled:cursor-not-allowed">
                  <span className="flex-1">{tooEarly ? 'Waiting for the room to open' : 'Join interview'}</span><span><ArrowRight size={16} /></span>
                </button>
                {roomOpen && joinHint && <p className="mt-3 text-ui text-amber-200/80">{joinHint}</p>}
                <p className="mt-4 text-ui text-cream/60">{typedMode ? 'Each question is spoken and shown on screen; type your answer and send it.' : 'Headphones help, and a quiet spot.'} The interview starts as soon as you join.</p>
              </div>
            </section>
            {tourOpen && (
              <WorkspaceTour rules={room.ai_rules} task={room.coding_task} defend={(room.stages || []).some(s => s.type === 'defend')} build={(room.stages || []).some(s => s.type === 'build')}
                onClose={(result) => { setTourOpen(false); if (result === 'done') setTourDone(true); }} />
            )}
          </div>
        )}

        {stage === STAGE.CONNECTING && (
          <div className="m-auto text-center">
            <VoiceRing state="thinking" level={0} />
            <p className="mt-8 text-caption text-cream/60">Connecting to your interviewer</p>
          </div>
        )}

        {stage === STAGE.LIVE && workspaceClient && (
          <div className="flex-1 min-h-0 flex flex-col h-[calc(100vh-4rem)]">
            <FullscreenGate record={recordIntegrity} active={!codingOver}>
              <WorkspaceView client={workspaceClient} onStage={onWorkStage} onEnded={() => { setCodingOver(true); setTimeout(continueAfterCoding, 2500); }}
                endedLabel="That's the end of the coding exercise."
                endedActions={stages.list.some(s => s.type === 'defend' && s.status !== 'done') && (
                  <p className="text-ui text-cream/60">Your interviewer is preparing a few questions about your work…</p>
                )} />
            </FullscreenGate>
          </div>
        )}

        {stage === STAGE.LIVE && !workspaceClient && readCode && (
          <ReadCodeView read={readCode}>
            <div className="px-5 py-4 border-b border-white/[0.07] shrink-0">
              <p className={`text-caption font-medium min-h-[1rem] flex items-center gap-2 ${agentState === 'speaking' ? 'text-signal-300' : agentState === 'listening' && !muted ? 'text-brand-400' : 'text-cream/60'}`} aria-live="polite">
                {agentState === 'speaking' ? <Volume2 size={12} /> : agentState === 'listening' && !muted ? <Mic size={12} />
                  : agentState === 'thinking' || agentState === 'processing' ? <Loader2 size={12} className="animate-spin" /> : null}
                {status.label || 'Standing by'}
              </p>
              {lastQuestion && <p key={lastQuestion} className="mt-3 text-title leading-snug text-cream animate-fade-up">{lastQuestion}</p>}
              {liveCaption && agentState === 'listening' && <p className="mt-3 text-ui italic text-cream/60">“{liveCaption}”</p>}
              {connectionLost && <p className="mt-3 text-caption font-medium text-rose-300">Connection lost · reconnecting</p>}
              {notice && <p className="mt-3 text-ui text-amber-300">{notice}</p>}
            </div>
            <div className="p-3 border-b border-white/[0.07] shrink-0">{answerControls}</div>
            {transcriptPanel}
          </ReadCodeView>
        )}

        {/* On wide screens the row is exactly the window's height below the header (an auto row would grow with
            the transcript, and its scrolling to the latest turn would push the header off screen): the
            transcript scrolls in its column, and a long question scrolls in its own. */}
        {stage === STAGE.LIVE && !workspaceClient && !readCode && (
          <div className="flex-1 grid lg:grid-cols-[1fr_400px] lg:grid-rows-[minmax(0,1fr)] min-h-0 max-h-[calc(100vh-4rem)]">
            <section className="relative flex flex-col items-center justify-center-safe px-6 sm:px-10 py-10 gap-10 min-h-0 lg:overflow-y-auto">
              <VoiceRing state={(typedMode || typing) && agentState === 'idle' ? 'typing' : muted && agentState === 'listening' ? 'muted' : agentState} level={micLevel} />
              <div className="text-center max-w-[760px]">
                <p className={`text-caption font-medium min-h-[1rem] ${agentState === 'speaking' ? 'text-signal-300' : agentState === 'listening' && !muted ? 'text-brand-400' : 'text-cream/60'}`} aria-live="polite">{status.label || 'Standing by'}</p>
                {lastQuestion && <p key={lastQuestion} className="display text-heading sm:text-page-lg leading-[1.18] mt-5 text-cream animate-fade-up">{lastQuestion}</p>}
                {liveCaption && agentState === 'listening' && <p className="mt-6 text-title italic text-cream/60">“{liveCaption}”</p>}
                {connectionLost && <p className="mt-6 text-caption font-medium text-rose-300">Connection lost · reconnecting</p>}
                {notice && <p className="mt-6 text-ui text-amber-300">{notice}</p>}
              </div>

              <div className="w-full max-w-[720px]">
                {answerControls}
              </div>
            </section>

            <aside className="hidden lg:flex flex-col min-h-0 border-l border-white/[0.07] bg-ink-2/40">
              {transcriptPanel}
            </aside>
          </div>
        )}

        {stage === STAGE.ENDED && (
          <div className="m-auto max-w-lg w-full px-6 text-center animate-fade-up">
            <svg width="64" height="64" viewBox="0 0 64 64" className="mx-auto" aria-hidden="true">
              <rect x="1" y="1" width="62" height="62" fill="none" stroke="rgba(236,232,223,.18)" />
              <path d="M20 33l8 8 16-18" fill="none" stroke="#f45f27" strokeWidth="3" pathLength="1" strokeDasharray="1" style={{ animation: 'draw .7s .15s var(--ease-out-expo) both' }} />
            </svg>
            <p className="eyebrow mt-8 text-cream/60">Interview complete</p>
            <h1 className="display text-display-s mt-3">Thank you, {firstName}.</h1>
            <p className="mt-5 text-title leading-relaxed text-cream/60">
              {endInfo?.questions_answered
                ? `Your ${endInfo.questions_answered} answer${endInfo.questions_answered === 1 ? ' has' : 's have'} been submitted.`
                : 'Your session has ended.'}{' '}
              The hiring team will review the conversation and email you about next steps. You can close this tab.
            </p>
            <RateInterview roomId={roomId} />
            <button type="button" onClick={() => setHelp({ pick: 'problem' })} className="mt-6 text-ui font-medium text-cream/60 hover:text-cream underline underline-offset-[3px] decoration-white/20">
              Something went wrong? Tell the hiring team
            </button>
          </div>
        )}
      </main>
    </div>
  );
}

function DockButton({ icon: Icon, children, primary, disabled, onClick, tone }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled}
      className={`flex-1 min-w-[120px] h-12 px-4 inline-flex items-center justify-center gap-2 text-ui font-medium transition-colors disabled:opacity-30 disabled:cursor-not-allowed
        ${primary ? 'bg-brand-500 text-ink hover:bg-brand-400' : tone === 'rose' ? 'text-rose-300 bg-rose-500/10' : 'text-cream/80 hover:text-cream hover:bg-white/[0.05]'}`}>
      <Icon size={14} />{children}
    </button>
  );
}

/** Radial "signal" ring: bars react to the mic while listening, pulse while the interviewer speaks. */
function VoiceRing({ state, level = 0 }) {
  const N = 72;
  const listening = state === 'listening';
  const speaking = state === 'speaking';
  const busy = state === 'thinking' || state === 'processing';
  const color = speaking ? '#7f98ff' : listening ? '#f45f27' : state === 'muted' ? '#fb7185' : 'rgba(236,232,223,.35)';
  return (
    <div className="relative w-[220px] h-[220px] sm:w-[260px] sm:h-[260px] [--r:74px] sm:[--r:88px]" aria-hidden="true">
      <div className="absolute inset-0 rounded-full border border-white/[0.06]" />
      <div className="absolute inset-[18%] rounded-full border border-dashed border-white/[0.09]" style={busy ? { animation: 'spin 6s linear infinite' } : undefined} />
      {Array.from({ length: N }, (_, i) => {
        const wobble = Math.abs(Math.sin(i * 2.399)) * 0.6 + 0.4;
        const len = listening ? 6 + level * 46 * wobble : 6;
        return (
          <span key={i} className="absolute left-1/2 top-1/2 w-0 h-0" style={{ transform: `rotate(${(i / N) * 360}deg) translateY(calc(-1 * var(--r)))` }}>
            <span className="absolute bottom-0 left-0 block w-[2px] -translate-x-1/2 rounded-full transition-[height] duration-75"
              style={{ height: `${len}px`, background: color, opacity: listening ? 0.35 + level * 0.65 * wobble : 0.55,
                animation: speaking ? `ring-bar .9s ${(i % 9) * 0.07}s ease-in-out infinite alternate` : undefined }} />
          </span>
        );
      })}
      <div className="absolute inset-[30%] rounded-full flex items-center justify-center transition-colors duration-300" style={{ background: speaking ? 'rgba(91,124,255,.12)' : listening ? 'rgba(244,95,39,.1)' : 'rgba(255,255,255,.03)' }}>
        {speaking ? <Volume2 size={28} strokeWidth={1.5} className="text-signal-300" />
          : listening ? <Mic size={28} strokeWidth={1.5} className="text-brand-400" />
          : state === 'muted' ? <MicOff size={28} strokeWidth={1.5} className="text-rose-300" />
          : state === 'typing' ? <Keyboard size={28} strokeWidth={1.5} className="text-brand-400" />
          : <Loader2 size={26} strokeWidth={1.5} className={`text-cream/60 ${busy ? 'animate-spin' : ''}`} />}
      </div>
    </div>
  );
}
