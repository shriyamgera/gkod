import type { Report } from '@gkod/checks';
import { sizeText } from '../engine/browserModel/model';
import type { Answer, Step } from './run';

// What one side of the before and after screen says: how far it got, then what came of the answer.

export type Verdict =
  | { kind: 'no-code'; title: string; detail: string }
  | { kind: 'error'; title: string; detail: string }
  | { kind: 'ready'; title: string; detail: string }
  | { kind: 'problems'; title: string; detail: string; problems: string[] };

const NO_CODE: Record<NonNullable<Answer['noCode']>, string> = {
  'no-code': 'The answer has no OpenSCAD code in it.',
  'too-long': 'The answer is longer than any part needs, so it was not used.',
  blocked: 'The code calls something the site does not run.',
};

/** The answer's outcome, once it is compiled and checked; null while that is still going on. */
export function verdictOf(answer: Answer, report: Report | null): Verdict | null {
  if (answer.code === null) return { kind: 'no-code', title: 'No code to build', detail: NO_CODE[answer.noCode ?? 'no-code'] };
  const compiled = answer.compiled;
  if (!compiled) return null;
  if (!compiled.ok) return { kind: 'error', title: 'Didn’t compile', detail: compiled.error };
  if (!report) return null;
  const total = report.results.length;
  const failed = report.results.filter((r) => !r.ok);
  if (failed.length === 0) return { kind: 'ready', title: 'Ready to print', detail: `${total} of ${total} print checks pass` };
  return {
    kind: 'problems',
    title: `${failed.length} of ${total} print checks fail`,
    detail: `It compiles, but ${failed.length === 1 ? 'one check fails' : 'some checks fail'}.`,
    problems: failed.map((r) => r.detail),
  };
}

/** The line under a side while it runs. */
export function progressText(step: Step, bytes: number): string {
  switch (step.step) {
    case 'idle':
      return '';
    case 'waiting':
      return 'Waiting its turn. The two models run one at a time.';
    case 'downloading':
      return `Downloading the model: ${sizeText(step.loaded)} of ${sizeText(step.total ?? bytes)}`;
    case 'starting':
      return 'Starting the model on your graphics chip';
    case 'writing':
      return `Writing the code: ${step.tokens} tokens, ${Math.round(step.ms / 1000)} s`;
    case 'building':
      return 'Building the shape and running the print checks';
    case 'done':
      return '';
    case 'stopped':
      return 'Stopped.';
    case 'failed':
      return `Something went wrong: ${step.message}`;
  }
}

/** "Wrote 312 tokens in 14 s", or for a saved answer only its length. */
export function answerMeta(answer: Answer): string {
  const tokens = `${answer.tokens} tokens`;
  const limit = answer.finish === 'length' ? ', cut off at the 1024 token limit' : '';
  if (answer.writeMs === null) return `${tokens}${limit}`;
  return `${Math.max(1, Math.round(answer.writeMs / 1000))} s · ${tokens}${limit}`;
}
