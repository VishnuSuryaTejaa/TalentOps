import React from 'react';

/* An AI assistant reply as the workspace and the replay show it: ``` code blocks, `inline code`,
   and **bold** or *italic* words. Nothing else is markdown, so the reply's text shows as written. */

// *word* only between spaces or punctuation, so a product like 2*3*4 stays as it is
const EMPHASIS = /\*\*(\S(?:[^*\n]*?\S)?)\*\*|(^|[\s(])\*(\S(?:[^*\n]*?\S)?)\*(?=$|[\s.,;:!?)])/g;

function emphasis(text) {
  const out = [];
  let pos = 0;
  for (const m of text.matchAll(EMPHASIS)) {
    const start = m.index + (m[2]?.length || 0);       // keep the space before *word*
    out.push(text.slice(pos, start));
    out.push(m[1] != null
      ? <strong key={start} className="font-semibold text-cream">{m[1]}</strong>
      : <em key={start}>{m[3]}</em>);
    pos = m.index + m[0].length;
  }
  out.push(text.slice(pos));
  return out;
}

function inline(text) {
  return text.split(/`([^`\n]+)`/).map((s, i) => (i % 2
    ? <code key={i} className="px-1 py-px rounded-[3px] bg-white/[0.08] font-mono text-[11.5px] text-signal-100">{s}</code>
    : <React.Fragment key={i}>{emphasis(s)}</React.Fragment>));
}

export default function RichReply({ text }) {
  const parts = [];
  const re = /```[^\n`]*\n([\s\S]*?)```/g;
  let pos = 0;
  let m;
  while ((m = re.exec(text))) {
    if (m.index > pos) parts.push(['text', text.slice(pos, m.index)]);
    parts.push(['code', m[1].replace(/\n$/, '')]);
    pos = m.index + m[0].length;
  }
  if (pos < text.length) parts.push(['text', text.slice(pos)]);
  return parts.map(([kind, t], i) => (kind === 'code'
    ? <pre key={i} className="my-2 px-3 py-2 bg-black/40 border border-white/[0.06] rounded-[6px] font-mono text-[11.5px] leading-[1.55] text-cream/80 overflow-x-auto">{t}</pre>
    : <p key={i} className="whitespace-pre-wrap">{inline(t.replace(/^\n+|\n+$/g, ''))}</p>));
}
