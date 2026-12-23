// The measured results the home page quotes, in one place. Each comes from a scored run kept in the repo; none is
// rounded up or picked after the fact.

/** The locked test: 400 requests nothing was trained or tuned on, opened once at the end, every answer scored by code
 * (README, "The fine-tuned model"). Percentages, untrained → fine-tuned. */
export const LOCKED_TEST = {
  requests: 400,
  ready: { before: 31.8, after: 86.8 },
  exact: { before: 13.0, after: 27.3 },
} as const;

/** The 8-bit browser copies this site downloads, on 20 practice requests in Chrome on WebGPU (written by e2e/onnx/answer.mjs, scored like the test). Counts of 20,
 * untrained → fine-tuned. */
export const BROWSER_COPIES = {
  requests: 20,
  rows: [
    { label: 'Code compiles', before: 12, after: 20 },
    { label: 'Passes the print checks', before: 3, after: 20 },
    { label: 'Has the sizes asked for', before: 0, after: 20 },
  ],
} as const;

/** The dial knob request, run live on the before and after screen in Chrome: how long each model took to write its answer. */
export const LIVE_KNOB = { id: 's106-000057', baseSeconds: 14, trainedSeconds: 17 } as const;

export const percent = (value: number) => `${value.toFixed(1)}%`;
