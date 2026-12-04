/* How a candidate used the AI assistant, as short plain sentences for observers and reviewers.
   These are facts from the log (app/workspace/assistant.py), not a rating. */

/** "line 14" or "lines 14–16", for a [first, last] range of lines. */
export const lineSpan = ([a, b]) => (a === b ? `line ${a}` : `lines ${a}–${b}`);

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
const list = (items) => (items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`);

function afterApplying(applied, tested) {
  if (applied === 1) return tested ? 'Ran the tests after applying it.' : 'Didn’t run the tests after applying it.';
  if (tested === applied) return 'Ran the tests after applying each.';
  if (!tested) return 'Didn’t run the tests after applying them.';
  return `Ran the tests after ${tested} of the ${applied}.`;
}

export function assistantFacts(a) {
  if (!a) return [];
  if (a.mode === 'off') return ['No AI assistant in this exercise.'];
  const mode = a.mode === 'pair' ? 'Pair' : 'Explain';
  const used = a.used || 0;
  const out = [used ? `AI assistant (${mode}): ${used} of ${a.max_messages} messages.` : `AI assistant (${mode}): not used.`];
  if (a.withheld) out.push(`${a.withheld === 1 ? 'One answer was' : `${a.withheld} answers were`} held back until they wrote a hypothesis.`);
  if (a.offered) {
    const did = [a.applied && `applied ${a.applied}`, a.dismissed && `dismissed ${a.dismissed}`,
      a.stale && `${a.stale} no longer matched their file`].filter(Boolean);
    out.push(`It suggested ${plural(a.offered, 'change')}${did.length ? `: they ${list(did)}` : ', and they didn’t act on them'}.`);
    if (a.applied) out.push(afterApplying(a.applied, a.tested_after_applying || 0));
  }
  if (a.hypothesis_gate && used) {
    const tickets = Object.keys(a.hypotheses || {}).sort((x, y) => x - y);
    out.push(tickets.length ? `Wrote a hypothesis for ticket${tickets.length === 1 ? '' : 's'} ${list(tickets)}.`
      : `Wrote no hypothesis${a.mode === 'pair' && !a.offered ? ', so the assistant couldn’t suggest changes' : ''}.`);
  }
  return out;
}

/** The latest hypothesis for each ticket: [{ ticket, text, revised }]. */
export function latestHypotheses(a) {
  return Object.entries(a?.hypotheses || {}).sort(([x], [y]) => x - y)
    .map(([ticket, entries]) => ({ ticket, text: entries[entries.length - 1]?.text, revised: entries.length - 1 }));
}
