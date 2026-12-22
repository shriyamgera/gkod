import { describe, expect, it } from 'vitest';
import type { BrowserModelState, GenerateOptions } from '../engine/browserModel/store';
import { StoppedError } from '../engine/browserModel/store';
import type { GenerationResult } from '../engine/browserModel/messages';
import { SYSTEM_INSTRUCTION } from '../engine/prompts';
import type { CompileResult } from '../scad/types';
import { comparePrompt, type ModelStore, readAnswer, runComparison, runOrder, type Side, type Step } from './run';

const CODE = 'size = 20; // [10:1:40]\ncube(size);';

// A model store that records what was asked of it, with the same states as the real one.
class FakeStore implements ModelStore {
  state: BrowserModelState = { status: 'cached' };
  listeners = new Set<() => void>();
  prompts: string[] = [];
  options: GenerateOptions[] = [];
  holding = false;
  stopWriting: ((e: Error) => void) | null = null;
  constructor(
    readonly name: string,
    readonly log: string[],
    readonly answer = `\`\`\`openscad\n${CODE}\n\`\`\``,
    readonly hang = false,
  ) {}
  snapshot = () => this.state;
  subscribe = (fn: () => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };
  set(state: BrowserModelState) {
    this.state = state;
    this.listeners.forEach((fn) => fn());
  }
  check = async () => this.state;
  async load() {
    this.log.push(`load ${this.name}`);
    this.holding = true;
    if (this.state.status === 'absent') this.set({ status: 'downloading', loaded: 5, total: 10 });
    this.set({ status: 'starting' });
    this.set({ status: 'ready', gpu: 'gpu' });
  }
  async unload() {
    if (!this.holding) return;
    this.log.push(`unload ${this.name}`);
    this.holding = false;
    this.stopWriting?.(new StoppedError('Stopped.'));
    this.set({ status: 'cached' });
  }
  generate(text: string, opts: GenerateOptions = {}): Promise<GenerationResult> {
    this.log.push(`write ${this.name}`);
    this.prompts.push(text);
    this.options.push(opts);
    opts.onText?.('```', 8);
    if (this.hang) return new Promise((_done, fail) => (this.stopWriting = fail));
    return Promise.resolve({ text: this.answer, tokens: 42, promptTokens: 400, finish: 'stop', ms: 1500 });
  }
}

const compiled: CompileResult = { ok: true, stl: new ArrayBuffer(0), params: [], log: [], ms: 5 };

function setup({ baseAnswer, hang = false }: { baseAnswer?: string; hang?: boolean } = {}) {
  const log: string[] = [];
  const models = { base: new FakeStore('base', log, baseAnswer), trained: new FakeStore('trained', log, undefined, hang) };
  const steps: Record<Side, Step[]> = { base: [], trained: [] };
  const compile = async (code: string) => {
    log.push(`compile ${code.trim() === CODE ? 'code' : '?'}`);
    return compiled;
  };
  return { log, models, steps, compile, onStep: (side: Side, step: Step) => steps[side].push(step) };
}

describe('comparePrompt', () => {
  it('is the Make screen’s prompt for our model: the system prompt, then the request words', () => {
    const text = comparePrompt('  a 20 mm cube ');
    expect(text).toBe(`<|im_start|>system\n${SYSTEM_INSTRUCTION}<|im_end|>\n<|im_start|>user\nMake this part: a 20 mm cube<|im_end|>\n<|im_start|>assistant\n`);
  });
});

describe('runOrder', () => {
  const at = (status: BrowserModelState['status']) => ({ snapshot: () => ({ status }) as BrowserModelState });
  it('starts with the untrained model, unless ours is the one already on the GPU', () => {
    expect(runOrder({ base: at('cached'), trained: at('cached') })).toEqual(['base', 'trained']);
    expect(runOrder({ base: at('cached'), trained: at('ready') })).toEqual(['trained', 'base']);
    expect(runOrder({ base: at('ready'), trained: at('absent') })).toEqual(['base', 'trained']);
  });
});

describe('readAnswer', () => {
  it('finds the code the way every engine’s answer is read', () => {
    expect(readAnswer('```openscad\ncube(1);\n```', { tokens: 3, finish: 'stop', writeMs: 1, loadMs: 2 })).toMatchObject({ code: 'cube(1);\n', noCode: null });
    expect(readAnswer('I cannot help with that.', { tokens: 3, finish: 'stop', writeMs: 1, loadMs: 2 })).toMatchObject({ code: null, noCode: 'no-code' });
  });
});

describe('runComparison', () => {
  it('runs the two models one after the other, never both loaded, with the same prompt and limits', async () => {
    const { log, models, steps, compile, onStep } = setup();
    await runComparison({ request: 'a cube', models, compile, signal: new AbortController().signal, onStep, now: () => 0 });
    expect(log).toEqual(['load base', 'write base', 'compile code', 'unload base', 'load trained', 'write trained', 'compile code']);
    expect(models.base.prompts).toEqual(models.trained.prompts);
    expect(models.base.options[0]?.maxTokens).toBe(models.trained.options[0]?.maxTokens);
    for (const side of ['base', 'trained'] as const) {
      expect(steps[side].map((s) => s.step)).toEqual(['waiting', 'starting', 'writing', 'writing', 'building', 'done']);
      expect(steps[side].at(-1)).toMatchObject({ step: 'done', answer: { code: `${CODE}\n`, tokens: 42, writeMs: 1500, compiled } });
    }
  });

  it('unloads ours first when it is the one on the GPU, and goes first with it', async () => {
    const { log, models, compile, onStep } = setup();
    models.trained.holding = true;
    models.trained.state = { status: 'ready', gpu: 'gpu' };
    await runComparison({ request: 'a cube', models, compile, signal: new AbortController().signal, onStep });
    expect(log.slice(0, 4)).toEqual(['load trained', 'write trained', 'compile code', 'unload trained']);
    expect(log.slice(4)).toEqual(['load base', 'write base', 'compile code']);
  });

  it('shows the download with its sizes', async () => {
    const { models, steps, compile, onStep } = setup();
    models.base.state = { status: 'absent' };
    await runComparison({ request: 'a cube', models, compile, signal: new AbortController().signal, onStep });
    expect(steps.base).toContainEqual({ step: 'downloading', loaded: 5, total: 10 });
  });

  it('says so when an answer has no code, and compiles nothing for it', async () => {
    const { log, steps, models, compile, onStep } = setup({ baseAnswer: 'Here is a cube for you.' });
    await runComparison({ request: 'a cube', models, compile, signal: new AbortController().signal, onStep });
    expect(steps.base.at(-1)).toMatchObject({ step: 'done', answer: { code: null, noCode: 'no-code', compiled: null } });
    expect(log.filter((l) => l.startsWith('compile'))).toHaveLength(1);
  });

  it('stops the model that is writing when Stop is pressed, and keeps the finished side', async () => {
    const { models, steps, compile, onStep } = setup({ hang: true });
    const controller = new AbortController();
    const run = runComparison({ request: 'a cube', models, compile, signal: controller.signal, onStep });
    await new Promise((done) => setTimeout(done, 0));
    expect(steps.trained.at(-1)?.step).toBe('writing');
    controller.abort();
    await run;
    expect(steps.trained.at(-1)).toEqual({ step: 'stopped' });
    expect(steps.base.at(-1)?.step).toBe('done');
    expect(models.trained.holding).toBe(false);
  });

  it('runs nothing once stopped before it starts', async () => {
    const { log, steps, models, compile, onStep } = setup();
    const controller = new AbortController();
    controller.abort();
    await runComparison({ request: 'a cube', models, compile, signal: controller.signal, onStep });
    expect(log).toEqual([]);
    expect(steps.base.at(-1)).toEqual({ step: 'stopped' });
    expect(steps.trained.at(-1)).toEqual({ step: 'stopped' });
  });

  it('reports a model that failed to load and still runs the other', async () => {
    const { steps, models, compile, onStep } = setup();
    models.base.load = async () => {
      throw new Error('no WebGPU adapter');
    };
    await runComparison({ request: 'a cube', models, compile, signal: new AbortController().signal, onStep });
    expect(steps.base.at(-1)).toEqual({ step: 'failed', message: 'no WebGPU adapter' });
    expect(steps.trained.at(-1)?.step).toBe('done');
  });
});
