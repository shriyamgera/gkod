import { MAX_TOKENS } from '../engine/browserModel/config';
import type { BrowserModelState, GenerateOptions } from '../engine/browserModel/store';
import { StoppedError } from '../engine/browserModel/store';
import type { GenerationResult } from '../engine/browserModel/messages';
import { promptText } from '../engine/browserModel/chat';
import { extractCode } from '../engine/extract';
import { SYSTEM_INSTRUCTION, userText } from '../engine/prompts';
import type { CompileResult } from '../scad/types';

// The before and after screen: one request, the untrained model and ours, each in this browser on WebGPU. Both get
// the very same prompt text (the site's system prompt and request words, in the chat format the fine-tuning used),
// greedy decoding and the same token limit, so the only difference is the training. The two models run one after
// the other, never both on the GPU at once: the one not running is unloaded before the other loads.

export type Side = 'base' | 'trained';
export const SIDES: Side[] = ['base', 'trained'];

// What one side's model wrote, and what came of it.
export type Answer = {
  text: string;
  // the OpenSCAD code in it, or null with the reason there is none
  code: string | null;
  noCode: 'no-code' | 'too-long' | 'blocked' | null;
  tokens: number;
  finish: 'stop' | 'length';
  // writing time; null for a saved answer (its time was taken while other jobs shared the GPU)
  writeMs: number | null;
  // from pressing Compare to the model being ready: the download or the start from the cache
  loadMs: number | null;
  // the compile and print checks, null while they run or when there is no code
  compiled: CompileResult | null;
};

export type Step =
  | { step: 'idle' }
  | { step: 'waiting' }
  | { step: 'downloading'; loaded: number; total: number | null }
  | { step: 'starting' }
  | { step: 'writing'; tokens: number; ms: number }
  | { step: 'building'; answer: Answer }
  | { step: 'done'; answer: Answer }
  | { step: 'stopped' }
  | { step: 'failed'; message: string };

// The part of a browser model's store this needs (createBrowserModelStatus gives all of it).
export type ModelStore = {
  snapshot(): BrowserModelState;
  subscribe(fn: () => void): () => void;
  check(): Promise<BrowserModelState>;
  load(): Promise<void>;
  unload(): Promise<void>;
  generate(text: string, opts?: GenerateOptions): Promise<GenerationResult>;
};

export type Compile = (code: string) => Promise<CompileResult>;

/** The prompt both models get: the same words the Make screen sends our model. */
export function comparePrompt(request: string): string {
  return promptText(SYSTEM_INSTRUCTION, userText({ kind: 'create', prompt: request }));
}

/** The model already on the GPU goes first, so a second comparison needs one start, not two. Else the untrained one. */
export function runOrder(models: Record<Side, Pick<ModelStore, 'snapshot'>>): Side[] {
  const on = (side: Side) => {
    const status = models[side].snapshot().status;
    return status === 'ready' || status === 'starting';
  };
  return on('trained') && !on('base') ? ['trained', 'base'] : ['base', 'trained'];
}

/** An answer as text, with the code found in it the way every engine's answer is read. */
export function readAnswer(text: string, meta: { tokens: number; finish: 'stop' | 'length'; writeMs: number | null; loadMs: number | null }): Answer {
  const extracted = extractCode(text);
  // code that calls something the site does not run is still compiled, so the compiler's own message says why
  const code = extracted.ok ? extracted.code : extracted.problem === 'blocked' ? (extracted.code ?? null) : null;
  return {
    text,
    code,
    noCode: code !== null || extracted.ok ? null : extracted.problem,
    ...meta,
    compiled: null,
  };
}

type Options = {
  request: string;
  models: Record<Side, ModelStore>;
  compile: Compile;
  signal: AbortSignal;
  onStep: (side: Side, step: Step) => void;
  now?: () => number;
};

export async function runComparison({ request, models, compile, signal, onStep, now = () => performance.now() }: Options): Promise<void> {
  const prompt = comparePrompt(request);
  const order = runOrder(models);
  for (const side of order) onStep(side, { step: 'waiting' });
  const builds: Promise<void>[] = [];

  for (const [i, side] of order.entries()) {
    if (signal.aborted) {
      for (const rest of order.slice(i)) onStep(rest, { step: 'stopped' });
      break;
    }
    const store = models[side];
    // never two models on the GPU: the other one goes first
    for (const other of SIDES) if (other !== side) await models[other].unload();
    if (signal.aborted) {
      for (const rest of order.slice(i)) onStep(rest, { step: 'stopped' });
      break;
    }

    const started = now();
    const follow = () => {
      const state = store.snapshot();
      if (state.status === 'downloading') onStep(side, { step: 'downloading', loaded: state.loaded, total: state.total });
      else if (state.status === 'starting') onStep(side, { step: 'starting' });
    };
    const stopListening = store.subscribe(follow);
    // Stop ends this model's worker, whatever it is doing: downloading, starting or writing
    const onAbort = () => void store.unload();
    signal.addEventListener('abort', onAbort, { once: true });
    try {
      await store.check();
      follow();
      await store.load();
      const loadMs = Math.round(now() - started);
      const writing = now();
      onStep(side, { step: 'writing', tokens: 0, ms: 0 });
      const result = await store.generate(prompt, {
        signal,
        maxTokens: MAX_TOKENS,
        onText: (_text, tokens) => onStep(side, { step: 'writing', tokens, ms: now() - writing }),
      });
      const answer = readAnswer(result.text, { tokens: result.tokens, finish: result.finish, writeMs: result.ms, loadMs });
      builds.push(build(side, answer, compile, onStep));
    } catch (thrown) {
      if (thrown instanceof StoppedError || signal.aborted) {
        for (const rest of order.slice(i)) onStep(rest, { step: 'stopped' });
        break;
      }
      onStep(side, { step: 'failed', message: thrown instanceof Error ? thrown.message : String(thrown) });
    } finally {
      stopListening();
      signal.removeEventListener('abort', onAbort);
    }
  }
  // the first answer's compile runs while the second model writes; wait for both
  await Promise.all(builds);
}

/** Compiles an answer's code and runs the print checks on it (or reports that there was no code). */
export async function build(side: Side, answer: Answer, compile: Compile, onStep: (side: Side, step: Step) => void): Promise<void> {
  if (answer.code === null) {
    onStep(side, { step: 'done', answer });
    return;
  }
  onStep(side, { step: 'building', answer });
  const compiled = await compile(answer.code);
  onStep(side, { step: 'done', answer: { ...answer, compiled } });
}
