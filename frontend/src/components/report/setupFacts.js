/* How the candidate took the interview, in words (SetupSummary.jsx shows them): what the lobby's pre-flight
   check found and how they answered (app/rooms/accommodations.py). */

/** [{ text, warn? }] from a room's pre-flight record. */
export function preflightFacts(p, typed) {
  if (!p) return [];
  const out = [];
  if (!typed || p.mic === 'ok') {
    out.push({ ok: { text: 'microphone working' }, denied: { text: 'microphone blocked', warn: true },
      unsupported: { text: 'no microphone support', warn: true } }[p.mic] || { text: 'microphone not checked', warn: !typed });
  }
  out.push({ heard: { text: 'heard the test sound' }, not_heard: { text: 'didn’t hear the test sound', warn: true } }[p.speaker]
    || { text: 'skipped the speaker check' });
  out.push({ one: { text: 'one screen' }, extended: { text: 'a second screen was connected', warn: true } }[p.screens]
    || { text: 'browser can’t tell about screens' });
  if (p.fullscreen === 'unsupported') out.push({ text: 'browser can’t go full screen', warn: true });
  if (p.window === 'small') out.push({ text: 'narrow window for the coding exercise', warn: true });
  if (p.tour === 'done') out.push({ text: 'took the workspace tour' });
  if (p.tour === 'skipped') out.push({ text: 'skipped the workspace tour' });
  if (p.browser) out.push({ text: p.browser });
  return out;
}

/** "Spoke their answers", "Typed their answers (arranged)", … */
export function answersFact({ answerMode, typedReason, typedAnswers = 0 }) {
  if (answerMode === 'typed') {
    return typedReason === 'accommodation' ? 'Typed their answers, as arranged'
      : 'Typed their answers: their microphone couldn’t be used';
  }
  if (answerMode === 'voice') return typedAnswers ? `Spoke their answers, and typed ${typedAnswers}` : 'Spoke their answers';
  return null;
}
