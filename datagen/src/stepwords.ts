// The words of a step-by-step create (runs 5a and 5b): the site's own words for the request, then what each step answers
// with. Training rows and the benchmark both read them from here, through `gkod batch`, so the wording cannot drift.
import { userText } from '../../app/src/engine/prompts.ts';

/** The step plans there are: `sketch` is the flat outline, then the whole part; `body` has the main body in between. */
export const STEP_PLANS = ['sketch', 'body'] as const;
export type StepPlan = (typeof STEP_PLANS)[number];

const OUTLINE = 'Step 1: draw only the flat outline of the main body, extruded 1 mm, with only the sizes the outline uses.';
const STEP_ANSWER = 'Answer with the code of this step in one code block.';
const WHOLE_ANSWER = 'Answer with the whole code in one code block.';

const FIRST: Record<StepPlan, string> = {
  sketch: ['Build it in two steps.', OUTLINE, STEP_ANSWER].join('\n'),
  body: ['Build it in three steps.', OUTLINE, STEP_ANSWER].join('\n'),
};

const NEXT: Record<StepPlan, string[]> = {
  sketch: [`Step 2: write the whole part from this outline. Keep its sizes, names and values the same.\n${WHOLE_ANSWER}`],
  body: [
    `Step 2: make only the main body from this outline, at its full height, without the features on it (holes, slots, ribs and so on). Keep the sizes, names and values the same.\n${STEP_ANSWER}`,
    `Step 3: add the features and write the whole part. Keep the sizes, names and values of the body the same.\n${WHOLE_ANSWER}`,
  ],
};

/** The first turn's words, and the words of every later turn in order. */
export function stepTurns(plan: StepPlan, prompt: string): { user: string; next: string[] } {
  return { user: `${userText({ kind: 'create', prompt })}\n\n${FIRST[plan]}`, next: [...NEXT[plan]] };
}
