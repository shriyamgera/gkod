import { promptText } from './browserModel/chat';
import { BASE_MODEL, BROWSER_MODEL } from './browserModel/model';
import { type BrowserModelStatus, createBrowserModelStatus, StoppedError, type WorkerLike } from './browserModel/store';
import { extractCode } from './extract';
import { SYSTEM_INSTRUCTION, userText } from './prompts';
import type { Engine, EngineAnswer, EngineRequest, ModelChoice, RunOptions } from './types';

// Our model in the visitor's own browser, on WebGPU: no server, nothing typed leaves the computer. The same
// words as every engine (the site's system prompt and request text) in the chat format the model was trained on,
// decoded greedily as the benchmark did.

const makeWorker = () => new Worker(new URL('./browserModel/worker.ts', import.meta.url), { type: 'module' }) as unknown as WorkerLike;

export const browserModelStatus = createBrowserModelStatus({ base: BROWSER_MODEL.base, cacheName: BROWSER_MODEL.cacheName, makeWorker });

// The untrained model, in a worker of its own, for the before and after screen only. That screen never has both
// on the GPU at once: it unloads one before it loads the other.
export const baseModelStatus = createBrowserModelStatus({ base: BASE_MODEL.base, cacheName: BASE_MODEL.cacheName, makeWorker });

// a visitor who downloaded the model before can use it at once: look in the cache when the page opens (a quick look,
// no download)
if (typeof window !== 'undefined') void browserModelStatus.check();

export const BROWSER_MODELS: ModelChoice[] = [
  { id: BROWSER_MODEL.id, label: BROWSER_MODEL.label, note: 'Run 1 of our fine-tuned model, exported to ONNX with 8-bit weights for the GPU' },
];

export const BROWSER_ENGINE_MESSAGES = {
  notReady: 'Download our model first. It runs in this browser once it is downloaded.',
  picture: 'Our model reads words only. Take the picture off, or make a figurine from it instead.',
  noCode: 'Our model did not send any OpenSCAD code. Try again, or say it another way.',
  tooLong: 'Our model sent more code than a part needs, so it was not used. Try again.',
  cancelled: 'Stopped.',
  other: 'Something went wrong while our model was writing. Try again.',
} as const;

type Deps = { store?: BrowserModelStatus; now?: () => number };

export function createBrowserEngine({ store = browserModelStatus, now = () => performance.now() }: Deps = {}): Engine {
  async function run(req: EngineRequest, opts: RunOptions = {}): Promise<EngineAnswer> {
    const { signal } = opts;
    if (req.kind === 'create' && req.image) return { ok: false, problem: 'other', message: BROWSER_ENGINE_MESSAGES.picture };
    if (signal?.aborted) return { ok: false, problem: 'cancelled', message: BROWSER_ENGINE_MESSAGES.cancelled };
    const status = store.snapshot().status;
    if (status !== 'ready' && status !== 'cached' && status !== 'starting') {
      return { ok: false, problem: 'no-download', message: BROWSER_ENGINE_MESSAGES.notReady };
    }
    const started = now();
    opts.onProgress?.(status === 'ready' ? 'Our model is writing the code' : 'Starting our model');
    try {
      const result = await store.generate(promptText(SYSTEM_INSTRUCTION, userText(req)), {
        signal,
        onText: () => opts.onProgress?.(`Our model is writing the code (${Math.round((now() - started) / 1000)} s)`),
      });
      const extracted = extractCode(result.text);
      if (!extracted.ok) {
        const message =
          extracted.problem === 'no-code' ? BROWSER_ENGINE_MESSAGES.noCode : extracted.problem === 'too-long' ? BROWSER_ENGINE_MESSAGES.tooLong : extracted.message;
        return { ok: false, problem: extracted.problem, message, model: BROWSER_MODEL.id, ...(extracted.code ? { code: extracted.code } : {}) };
      }
      return { ok: true, code: extracted.code, model: BROWSER_MODEL.id, ms: Math.round(now() - started) };
    } catch (thrown) {
      if (thrown instanceof StoppedError || signal?.aborted) return { ok: false, problem: 'cancelled', message: BROWSER_ENGINE_MESSAGES.cancelled };
      return { ok: false, problem: 'other', message: BROWSER_ENGINE_MESSAGES.other, model: BROWSER_MODEL.id };
    }
  }

  return { id: 'browser', label: 'GKod model (in this browser)', models: BROWSER_MODELS, run };
}

export const browserEngine = createBrowserEngine();
