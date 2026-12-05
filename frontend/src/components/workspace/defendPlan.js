/* Wording shared by every staff view of the Defend stage's questions (app/agents/probe_planner.py). */

const short = (model = '') => model.replace(/^.*\//, '');

/** Who wrote the questions: the planner model, or the prepared questions when it wasn't available. */
export function plannedBy(plan) {
  if (plan.by === 'model') return `Planned by ${short(plan.model)} from the record of their work.`;
  if (plan.by === 'mixed') return `Planned by ${short(plan.model)}, topped up with prepared questions.`;
  return `Prepared questions: the planner wasn't available${plan.error ? ` (${String(plan.error).slice(0, 80)})` : ''}.`;
}

/** What each question is about. */
export const PROBE_KIND = { work: 'Their code', build: 'The feature', testing: 'Testing', assistant: 'AI assistant', process: 'How they worked', scenario: 'Judgment scenario' };
