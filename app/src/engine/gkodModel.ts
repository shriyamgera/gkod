import { extractCode } from './extract';
import { API_URL } from './modelServer';
import { SYSTEM_INSTRUCTION, userText } from './prompts';
import type { Engine, EngineAnswer, EngineRequest, ModelChoice, RunOptions } from './types';

// The API waits up to 180 s for the model; a little longer here so its own answer arrives first.
export const TIMEOUT_MS = 200_000;

export const GKOD_MODELS: ModelChoice[] = [
  { id: 'gkod', label: 'GKod 1.5B (fine-tuned)', note: 'Qwen2.5-Coder-1.5B with our LoRA adapter, trained on GKod parts' },
];

export const GKOD_MESSAGES = {
  noServer: 'Our model is not running on this computer. Start the API and ml/scripts/serve-model.sh (see the README).',
  busy: 'Our model is busy with another part. Try again in a moment.',
  timeout: 'Our model took too long to answer. Try again.',
  picture: 'Our model reads words only. Take the picture off, or make a figurine from it instead.',
  noCode: 'Our model did not send any OpenSCAD code. Try again, or say it another way.',
  tooLong: 'Our model sent more code than a part needs, so it was not used. Try again.',
  cancelled: 'Stopped.',
  other: 'Something went wrong while asking our model. Try again.',
} as const;

type Deps = { fetch?: typeof fetch; base?: string; timeoutMs?: number; now?: () => number };

// The same words as every engine (the site's system prompt and request text), so the model gets what it was trained
// on. The API decodes greedily, as the benchmark did.
export function createGkodModel({
  fetch: send = (input, init) => globalThis.fetch(input, init),
  base = API_URL,
  timeoutMs = TIMEOUT_MS,
  now = () => performance.now(),
}: Deps = {}): Engine {
  async function run(req: EngineRequest, opts: RunOptions = {}): Promise<EngineAnswer> {
    const { signal } = opts;
    if (req.kind === 'create' && req.image) return { ok: false, problem: 'other', message: GKOD_MESSAGES.picture };
    if (signal?.aborted) return { ok: false, problem: 'cancelled', message: GKOD_MESSAGES.cancelled };
    const controller = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);
    const stop = () => controller.abort();
    signal?.addEventListener('abort', stop);
    const started = now();
    try {
      opts.onProgress?.('Our model is writing the code');
      const response = await send(`${base}/make`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ system: SYSTEM_INSTRUCTION, user: userText(req) }),
        signal: controller.signal,
        cache: 'no-store',
      });
      const data = (await response.json().catch(() => null)) as Record<string, unknown> | null;
      const said = typeof data?.error === 'string' ? data.error : null;
      if (!response.ok) {
        if (response.status === 503) return { ok: false, problem: 'no-server', message: said ?? GKOD_MESSAGES.noServer };
        if (response.status === 429) return { ok: false, problem: 'busy', message: GKOD_MESSAGES.busy };
        if (response.status === 504) return { ok: false, problem: 'other', message: GKOD_MESSAGES.timeout };
        return { ok: false, problem: 'other', message: said ?? GKOD_MESSAGES.other };
      }
      const model = typeof data?.model === 'string' ? data.model : 'gkod';
      if (typeof data?.text !== 'string') return { ok: false, problem: 'other', message: GKOD_MESSAGES.other, model };
      const extracted = extractCode(data.text);
      if (!extracted.ok) {
        const message = extracted.problem === 'no-code' ? GKOD_MESSAGES.noCode : extracted.problem === 'too-long' ? GKOD_MESSAGES.tooLong : extracted.message;
        return { ok: false, problem: extracted.problem, message, model, ...(extracted.code ? { code: extracted.code } : {}) };
      }
      return { ok: true, code: extracted.code, model, ms: Math.round(now() - started) };
    } catch {
      if (signal?.aborted) return { ok: false, problem: 'cancelled', message: GKOD_MESSAGES.cancelled };
      if (timedOut) return { ok: false, problem: 'other', message: GKOD_MESSAGES.timeout };
      return { ok: false, problem: 'no-server', message: GKOD_MESSAGES.noServer };
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener('abort', stop);
    }
  }

  return { id: 'gkod', label: 'GKod model', models: GKOD_MODELS, run };
}

export const gkodModel = createGkodModel();
