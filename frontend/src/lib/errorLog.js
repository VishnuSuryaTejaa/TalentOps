/* The last few errors on this page, for problem reports (the staff Feedback button, the careers contact
   form and the interview room's "Need help?"). Only a short message and where it happened: never request
   bodies, page content or tokens. A report lists exactly what it attaches before it is sent. */
/* global __APP_VERSION__ */
import { browserName } from '../components/preflightChecks';

const KEEP = 10;
const recent = [];
let installed = false;

// A private message link or a signed-in token must never end up in a report.
const PRIVATE = /\b(?:ta|tr|tc|fb|fr)-[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{24}\b|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+\b/g;
const scrub = (text, limit) => String(text || '').replace(PRIVATE, '(private)').slice(0, limit);
const PRIVATE_LINK = /\b(?:ta|tr|tc|fb|fr)-[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{24}\b/;

export function recordError(message, where = '') {
  const text = scrub(message, 240);
  if (!text) return;
  recent.push({ message: text, where: scrub(where, 160), at: new Date().toISOString() });
  if (recent.length > KEEP) recent.shift();
}

export function installErrorLog() {
  if (installed || typeof window === 'undefined') return;
  installed = true;
  window.addEventListener('error', (e) => recordError(e.message, e.filename ? `${e.filename.split('/').pop()}:${e.lineno}` : ''));
  window.addEventListener('unhandledrejection', (e) => recordError(e.reason?.message || String(e.reason || 'Unhandled rejection'), 'promise'));
}

export function recentErrors() { return recent.slice(-5); }

export const APP_VERSION = typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : 'dev';

/** What a report attaches. `describeContext` turns it into the list the person sees before sending. */
export function technicalContext(extra = {}) {
  return {
    page: window.location.pathname.replace(PRIVATE_LINK, '(private link)'),      // a staff page's plain id is kept
    viewport: `${window.innerWidth}×${window.innerHeight}`,
    browser: browserName(),
    user_agent: (navigator.userAgent || '').slice(0, 240),
    app_version: APP_VERSION,
    online: navigator.onLine,
    errors: recentErrors(),
    ...extra,
  };
}

const ANSWER_MODE = { voice: 'Speaking', typed: 'Typing' };

/** Every field `technicalContext` attaches, as the person sees it before sending. */
export function describeContext(ctx) {
  const errors = ctx.errors?.length || 0;
  return [
    ['Page', ctx.page],
    ['Browser', ctx.browser || 'Unknown'],
    ['Browser details', ctx.user_agent],
    ['Screen size', ctx.viewport],
    ['Connection', ctx.online === false ? 'Offline' : 'Online'],
    ctx.answer_mode && ['Answering by', ANSWER_MODE[ctx.answer_mode] || ctx.answer_mode],
    ['App version', ctx.app_version],
    ['Recent errors on this page', errors ? `${errors}: ${ctx.errors.map(e => e.message).join('; ')}` : 'None'],
  ].filter(Boolean);
}
