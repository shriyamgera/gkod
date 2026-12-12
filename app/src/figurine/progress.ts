import type { JobStatus } from './api';
import { type FigurineSettings, STEP_LABELS, STEP_NAMES, stepHelp, stepSeconds, type StepName } from './engines';

// When each step started and ended, in ms since the job started, as seen while polling (to within one poll).
export type StepMarks = Partial<Record<StepName, { start: number; end?: number }>>;

export type StepRow = {
  name: StepName;
  label: string;
  help: string;
  state: 'done' | 'now' | 'wait';
  time: string;
};

const index = (name: StepName) => STEP_NAMES.indexOf(name);

/** Which steps are done, running or still to come, from the bridge's status. */
export function stepStates(status: Pick<JobStatus, 'state' | 'step' | 'steps'>): Record<StepName, StepRow['state']> {
  const states = {} as Record<StepName, StepRow['state']>;
  // before the first progress line the cut-out is what runs
  const current = status.step ?? 'cutout';
  for (const name of STEP_NAMES) {
    if (status.state === 'done' || status.steps[name] >= 100 || index(name) < index(current)) states[name] = 'done';
    else if (name === current && status.state === 'running') states[name] = 'now';
    else states[name] = 'wait';
  }
  return states;
}

/** The marks updated with one more status: a step starts when it is first seen running, ends when it is seen done. */
export function trackSteps(marks: StepMarks, status: Pick<JobStatus, 'state' | 'step' | 'steps' | 'ms'>): StepMarks {
  const states = stepStates(status);
  const next: StepMarks = { ...marks };
  // before the engine's first step line it may be waiting its turn: no step's clock starts yet
  if (status.state === 'running' && status.step === null) return next;
  for (const name of STEP_NAMES) {
    const state = states[name];
    if (state === 'wait') continue;
    const mark = next[name] ?? { start: status.ms };
    next[name] = state === 'done' && mark.end === undefined ? { ...mark, end: status.ms } : mark;
  }
  return next;
}

// the engine says it has started within a few seconds; longer than this with no step, it is waiting its turn
export const QUEUED_AFTER_MS = 20_000;

/** "14 s", "2 min 5 s" */
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`;
}

/** "0:00", "12:07" */
export function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** The five rows of the making screen, with how long each took, has taken so far, or usually takes. */
export function stepRows(
  status: Pick<JobStatus, 'state' | 'step' | 'steps'>,
  marks: StepMarks,
  elapsedMs: number,
  settings: FigurineSettings,
  views: number,
): StepRow[] {
  const states = stepStates(status);
  const expected = stepSeconds(settings, views);
  // no step has started yet: on a busy Mac the engine waits its turn for the graphics chip first
  const queued = status.state === 'running' && status.step === null && elapsedMs > QUEUED_AFTER_MS;
  return STEP_NAMES.map((name) => {
    const state = states[name];
    const mark = marks[name];
    if (queued && name === 'cutout') {
      return {
        name,
        label: 'Waiting for the owner’s Mac',
        help: 'Another job is using its graphics chip. This one starts as soon as it is free.',
        state,
        time: formatDuration(elapsedMs / 1000),
      };
    }
    let time: string;
    if (state === 'done') time = mark?.end !== undefined ? formatDuration((mark.end - mark.start) / 1000) : 'Done';
    else if (state === 'now') time = formatDuration((elapsedMs - (mark?.start ?? elapsedMs)) / 1000);
    else time = `about ${formatDuration(expected[name])}`;
    return { name, label: STEP_LABELS[name], help: stepHelp(name, settings, views), state, time };
  });
}

/** Seconds still to go, from the usual step times: the steps to come, and what is left of the one running. */
export function secondsLeft(
  status: Pick<JobStatus, 'state' | 'step' | 'steps'>,
  marks: StepMarks,
  elapsedMs: number,
  settings: FigurineSettings,
  views: number,
): number {
  if (status.state !== 'running') return 0;
  const states = stepStates(status);
  const expected = stepSeconds(settings, views);
  let left = 0;
  for (const name of STEP_NAMES) {
    if (states[name] === 'wait') left += expected[name];
    if (states[name] === 'now') {
      const spent = (elapsedMs - (marks[name]?.start ?? elapsedMs)) / 1000;
      left += Math.max(0, expected[name] - spent);
    }
  }
  return left;
}

/** "about 12 min left", "about 40 s left", or, once past the usual time, "a little longer than usual". */
export function leftText(seconds: number, running: boolean): string {
  if (!running) return '';
  if (seconds <= 0) return 'taking longer than usual';
  if (seconds < 60) return `about ${Math.max(5, Math.round(seconds / 5) * 5)} s left`;
  return `about ${Math.round(seconds / 60)} min left`;
}
