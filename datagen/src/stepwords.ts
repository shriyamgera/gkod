// The words of a step-by-step create (run 5a): the site's own words for the request, then what each step answers with.
// Training rows and the benchmark both read them from here, through `gkod batch`, so the wording cannot drift.
import { userText } from '../../app/src/engine/prompts.ts';

/** The step plans there are: `sketch` is the flat outline first, then the whole part. */
export const STEP_PLANS = ['sketch'] as const;
export type StepPlan = (typeof STEP_PLANS)[number];

const FIRST: Record<StepPlan, string> = {
  sketch: [
    'Build it in two steps.',
    'Step 1: draw only the flat outline of the main body, extruded 1 mm, with only the sizes the outline uses.',
    'Answer with the code of this step in one code block.',
  ].join('\n'),
};

const NEXT: Record<StepPlan, string[]> = {
  sketch: ['Step 2: write the whole part from this outline. Keep its sizes, names and values the same.\nAnswer with the whole code in one code block.'],
};

/** The first turn's words, and the words of every later turn in order. */
export function stepTurns(plan: StepPlan, prompt: string): { user: string; next: string[] } {
  return { user: `${userText({ kind: 'create', prompt })}\n\n${FIRST[plan]}`, next: [...NEXT[plan]] };
}
