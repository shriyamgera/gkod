import { downloadModel } from './download';
import type { BrowserWorkerReply, BrowserWorkerRequest } from './messages';
import { BrowserModel } from './runner';

// The model lives here, off the page's thread: the download, the GPU session and the token loop. One answer at a
// time; the page queues.

const scope = self as unknown as DedicatedWorkerGlobalScope;
const reply = (message: BrowserWorkerReply) => scope.postMessage(message);

let model: BrowserModel | null = null;
let loading: AbortController | null = null;
const answers = new Map<number, AbortController>();

function messageOf(thrown: unknown): string {
  return thrown instanceof Error ? thrown.message : String(thrown);
}

async function gpuName(): Promise<string> {
  const gpu = (navigator as Navigator & { gpu?: { requestAdapter(): Promise<{ info?: { vendor?: string; architecture?: string } } | null> } }).gpu;
  const info = (await gpu?.requestAdapter())?.info;
  const name = info ? `${info.vendor ?? ''} ${info.architecture ?? ''}`.trim() : '';
  return name || 'this computer’s GPU';
}

async function load(base: string, cacheName: string) {
  if (model) {
    reply({ type: 'ready', gpu: await gpuName() });
    return;
  }
  if (loading) return;
  loading = new AbortController();
  const { signal } = loading;
  try {
    const cache = await caches.open(cacheName).catch(() => null);
    let last = 0;
    const files = await downloadModel(base, {
      cache,
      signal,
      onProgress(loaded, total) {
        // a message every 1% or so is plenty for a progress bar
        if (loaded === total || loaded - last > 8_000_000) {
          last = loaded;
          reply({ type: 'progress', loaded, total });
        }
      },
    });
    reply({ type: 'starting' });
    model = await BrowserModel.load(files);
    reply({ type: 'ready', gpu: await gpuName() });
  } catch (thrown) {
    reply({ type: 'load-failed', message: messageOf(thrown), stopped: signal.aborted });
  } finally {
    loading = null;
  }
}

async function generate(id: number, text: string, maxTokens: number) {
  const controller = new AbortController();
  answers.set(id, controller);
  try {
    if (!model) throw new Error('The model is not loaded.');
    const g = await model.generate(text, {
      maxTokens,
      signal: controller.signal,
      onText: (sofar, tokens) => reply({ type: 'text', id, text: sofar, tokens }),
    });
    reply({ type: 'done', id, result: { text: g.text, tokens: g.tokens, promptTokens: g.promptTokens, finish: g.finish, ms: g.ms } });
  } catch (thrown) {
    reply({ type: 'failed', id, message: messageOf(thrown), stopped: controller.signal.aborted });
  } finally {
    answers.delete(id);
  }
}

async function forget(cacheName: string) {
  loading?.abort();
  for (const c of answers.values()) c.abort();
  await model?.dispose().catch(() => undefined);
  model = null;
  await caches.delete(cacheName).catch(() => false);
  reply({ type: 'forgotten' });
}

// The page ends this worker right after, which frees the GPU for another model; the session is released first so
// its buffers go at once instead of whenever the browser gets round to it.
async function unload() {
  loading?.abort();
  for (const c of answers.values()) c.abort();
  await model?.dispose().catch(() => undefined);
  model = null;
  reply({ type: 'unloaded' });
}

scope.onmessage = ({ data }: MessageEvent<BrowserWorkerRequest>) => {
  if (data.type === 'load') void load(data.base, data.cacheName);
  else if (data.type === 'stop-download') loading?.abort();
  else if (data.type === 'generate') void generate(data.id, data.text, data.maxTokens);
  else if (data.type === 'stop') answers.get(data.id)?.abort();
  else if (data.type === 'forget') void forget(data.cacheName);
  else if (data.type === 'unload') void unload();
};
