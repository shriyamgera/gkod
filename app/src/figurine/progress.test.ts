import { describe, expect, it } from 'vitest';
import type { StepName } from './engines';
import {
  aboutMinutes,
  chosenEngine,
  DEFAULT_SETTINGS,
  defaultEngine,
  modelName,
  offeredEngines,
  stepSeconds,
  takesViews,
  totalSeconds,
} from './engines';
import { clock, formatDuration, leftText, secondsLeft, stepRows, stepStates, trackSteps } from './progress';

const steps = (pct: Partial<Record<StepName, number>>) => ({ cutout: 0, shape: 0, surface: 0, cleanup: 0, check: 0, ...pct });

describe('the engines', () => {
  it('estimates from real runs: TRELLIS.2 about 15 minutes, Hunyuan about 6, 8 with views', () => {
    expect(aboutMinutes(totalSeconds(DEFAULT_SETTINGS, 0))).toBe('about 15 minutes');
    const hunyuan = { ...DEFAULT_SETTINGS, engine: 'hunyuan' as const };
    expect(aboutMinutes(totalSeconds(hunyuan, 0))).toBe('about 6 minutes');
    expect(aboutMinutes(totalSeconds(hunyuan, 2))).toBe('about 8 minutes');
    // carving adds a minute and a half to the clean-up
    expect(stepSeconds({ ...DEFAULT_SETTINGS, carve: true }, 0).cleanup - stepSeconds(DEFAULT_SETTINGS, 0).cleanup).toBe(90);
    expect(aboutMinutes(20)).toBe('about 1 minute');
    // cutting it into pieces adds 6 to 13 minutes
    expect(aboutMinutes(totalSeconds({ ...DEFAULT_SETTINGS, mode: 'parts' }, 0))).toBe('about 24 minutes');
  });

  it('names the model that really runs', () => {
    expect(modelName('trellis', 0)).toBe('TRELLIS.2');
    expect(modelName('trellis', 2)).toBe('TRELLIS.2');
    expect(modelName('hunyuan', 0)).toBe('Hunyuan3D-2mini');
    expect(modelName('hunyuan', 1)).toBe('Hunyuan3D-2mv');
  });

  it('offers Hunyuan only when the bridge on this Mac has it', () => {
    expect(offeredEngines(null)).toEqual(['trellis']);
    expect(offeredEngines([{ name: 'trellis' }])).toEqual(['trellis']);
    expect(offeredEngines([{ name: 'trellis' }, { name: 'hunyuan' }])).toEqual(['trellis', 'hunyuan']);
    expect(offeredEngines([{ name: 'hunyuan' }, { name: 'trellis' }])).toEqual(['trellis', 'hunyuan']);
    // only the owner-only engine set up: that is what runs
    expect(offeredEngines([{ name: 'hunyuan' }])).toEqual(['hunyuan']);
    expect(offeredEngines([])).toEqual(['trellis']);
    const engines = [
      { name: 'trellis', views: false },
      { name: 'hunyuan', views: true },
    ];
    expect(takesViews('trellis', engines)).toBe(false);
    expect(takesViews('hunyuan', engines)).toBe(true);
    expect(takesViews('hunyuan', null)).toBe(false);
  });

  it("starts with Hunyuan on the owner's Mac, where the bridge has it, and TRELLIS.2 everywhere else", () => {
    expect(defaultEngine(['trellis', 'hunyuan'])).toBe('hunyuan');
    expect(defaultEngine(['trellis'])).toBe('trellis');
    const both = [{ name: 'trellis' }, { name: 'hunyuan' }];
    expect(chosenEngine(null, both)).toBe('hunyuan');
    expect(chosenEngine('trellis', both)).toBe('trellis');
    // a pick this bridge does not offer falls back to its default
    expect(chosenEngine('hunyuan', [{ name: 'trellis' }])).toBe('trellis');
    expect(chosenEngine(null, null)).toBe('trellis');
  });
});

describe('the steps on the making screen', () => {
  it('marks the steps before the running one done', () => {
    expect(stepStates({ state: 'running', step: 'surface', steps: steps({ cutout: 100, shape: 100, surface: 40 }) })).toEqual({
      cutout: 'done',
      shape: 'done',
      surface: 'now',
      cleanup: 'wait',
      check: 'wait',
    });
    // before the first progress line the cut-out is what runs
    expect(stepStates({ state: 'running', step: null, steps: steps({}) }).cutout).toBe('now');
    expect(Object.values(stepStates({ state: 'done', step: 'check', steps: steps({}) }))).toEqual(Array(5).fill('done'));
    expect(stepStates({ state: 'cancelled', step: 'shape', steps: steps({ cutout: 100, shape: 30 }) }).shape).toBe('wait');
  });

  it('times each step from the polls that saw it start and end', () => {
    // waiting its turn before the first step line: no clock starts
    expect(trackSteps({}, { state: 'running', step: null, steps: steps({}), ms: 300_000 })).toEqual({});
    let marks = trackSteps({}, { state: 'running', step: 'cutout', steps: steps({ cutout: 20 }), ms: 1000 });
    marks = trackSteps(marks, { state: 'running', step: 'shape', steps: steps({ cutout: 100, shape: 5 }), ms: 8000 });
    marks = trackSteps(marks, { state: 'running', step: 'shape', steps: steps({ cutout: 100, shape: 60 }), ms: 400000 });
    expect(marks).toEqual({ cutout: { start: 1000, end: 8000 }, shape: { start: 8000 } });

    const status = { state: 'running' as const, step: 'shape' as const, steps: steps({ cutout: 100, shape: 60 }) };
    const rows = stepRows(status, marks, 402000, DEFAULT_SETTINGS, 0);
    expect(rows.map((row) => [row.name, row.state, row.time])).toEqual([
      ['cutout', 'done', '7 s'],
      ['shape', 'now', '6 min 34 s'],
      ['surface', 'wait', 'about 1 min 21 s'],
      ['cleanup', 'wait', 'about 1 min 21 s'],
      ['check', 'wait', 'about 3 s'],
    ]);
    expect(rows[1]!.help).toContain('TRELLIS.2 guesses the whole shape');
    expect(rows[3]!.help).toBe('Keeps the main piece at 300,000 triangles, stands it on an oval plinth');
  });

  it('says when the job is still waiting its turn on the owner\'s Mac', () => {
    const waiting = { state: 'running' as const, step: null, steps: steps({}) };
    expect(stepRows(waiting, {}, 5_000, DEFAULT_SETTINGS, 0)[0]!.label).toBe('Cutting out the picture');
    const queued = stepRows(waiting, {}, 600_000, DEFAULT_SETTINGS, 0)[0]!;
    expect(queued.label).toBe('Waiting for the owner’s Mac');
    expect(queued.time).toBe('10 min 0 s');
  });

  it('says how long is left from the usual times, and when it is past them', () => {
    const status = { state: 'running' as const, step: 'shape' as const, steps: steps({ cutout: 100, shape: 10 }) };
    const marks = { cutout: { start: 0, end: 7000 }, shape: { start: 7000 } };
    // 720 s of shape minus 120 s spent, then 81 + 81 + 3
    expect(secondsLeft(status, marks, 127000, DEFAULT_SETTINGS, 0)).toBe(765);
    expect(leftText(765, true)).toBe('about 13 min left');
    expect(leftText(42, true)).toBe('about 40 s left');
    expect(leftText(0, true)).toBe('taking longer than usual');
    expect(leftText(100, false)).toBe('');
    expect(secondsLeft({ ...status, state: 'done' }, marks, 1, DEFAULT_SETTINGS, 0)).toBe(0);
  });

  it('writes times plainly', () => {
    expect(formatDuration(7.4)).toBe('7 s');
    expect(formatDuration(892)).toBe('14 min 52 s');
    expect(clock(0)).toBe('0:00');
    expect(clock(727.9)).toBe('12:07');
  });
});
