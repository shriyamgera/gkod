import { useSyncExternalStore } from 'react';
import { isCached } from './download';
import type { BrowserWorkerReply, BrowserWorkerRequest, GenerationResult } from './messages';
import { MAX_TOKENS, webgpuAvailable } from './config';

// Our model in the visitor's browser: where it stands (no WebGPU, not downloaded, downloading, starting, ready) and
// the one worker that holds it. The model's files are kept in the browser's Cache Storage, so a visitor downloads
// them once; a later visit only starts the model from the cache, which takes seconds.

export type BrowserModelState =
  // the site has no model address, or this browser has no WebGPU: the engine is not offered
  | { status: 'off' }
  | { status: 'unsupported' }
  | { status: 'checking' }
  | { status: 'absent' }
  // in the cache, not started in this tab yet
  | { status: 'cached' }
  | { status: 'downloading'; loaded: number; total: number | null }
  | { status: 'starting' }
  | { status: 'ready'; gpu: string }
  | { status: 'error'; message: string };

export type WorkerLike = {
  postMessage(message: BrowserWorkerRequest): void;
  terminate(): void;
  onmessage: ((event: MessageEvent<BrowserWorkerReply>) => void) | null;
  onerror: ((event: ErrorEvent) => void) | null;
};

export type GenerateOptions = { signal?: AbortSignal; onText?: (text: string, tokens: number) => void; maxTokens?: number };

export const BROWSER_MESSAGES = {
  stopped: 'Stopped.',
  crashed: 'The model stopped working in this tab. Reload the page to start it again.',
  notReady: 'Download our model first.',
} as const;

type Deps = {
  base: string;
  cacheName: string;
  makeWorker: () => WorkerLike;
  supported?: () => boolean;
  openCache?: (name: string) => Promise<Cache | null>;
  deleteCache?: (name: string) => Promise<boolean>;
  // how long unload waits for the worker to release the GPU before ending it anyway
  unloadWaitMs?: number;
};

export class StoppedError extends Error {}

export function createBrowserModelStatus({
  base,
  cacheName,
  makeWorker,
  supported = webgpuAvailable,
  openCache = (name) => (typeof caches === 'undefined' ? Promise.resolve(null) : caches.open(name).catch(() => null)),
  deleteCache = (name) => (typeof caches === 'undefined' ? Promise.resolve(false) : caches.delete(name).catch(() => false)),
  unloadWaitMs = 3000,
}: Deps) {
  const listeners = new Set<() => void>();
  let state: BrowserModelState = !base ? { status: 'off' } : supported() ? { status: 'checking' } : { status: 'unsupported' };
  let worker: WorkerLike | null = null;
  let nextId = 1;
  let loadWaiters: { done: () => void; fail: (e: Error) => void }[] = [];
  const answers = new Map<number, { done: (r: GenerationResult) => void; fail: (e: Error) => void; onText?: GenerateOptions['onText'] }>();
  let queue: Promise<unknown> = Promise.resolve();

  function update(next: BrowserModelState) {
    state = next;
    listeners.forEach((listener) => listener());
  }

  function settleLoad(error: Error | null) {
    const waiting = loadWaiters;
    loadWaiters = [];
    for (const w of waiting) {
      if (error) w.fail(error);
      else w.done();
    }
  }

  function onReply(message: BrowserWorkerReply) {
    if (message.type === 'progress') update({ status: 'downloading', loaded: message.loaded, total: message.total });
    else if (message.type === 'starting') update({ status: 'starting' });
    else if (message.type === 'ready') {
      update({ status: 'ready', gpu: message.gpu });
      settleLoad(null);
    } else if (message.type === 'load-failed') {
      if (message.stopped) {
        update({ status: 'absent' });
        void check();
        settleLoad(new StoppedError(BROWSER_MESSAGES.stopped));
      } else {
        update({ status: 'error', message: message.message });
        settleLoad(new Error(message.message));
      }
    } else if (message.type === 'text') answers.get(message.id)?.onText?.(message.text, message.tokens);
    else if (message.type === 'done') {
      answers.get(message.id)?.done(message.result);
      answers.delete(message.id);
    } else if (message.type === 'failed') {
      answers.get(message.id)?.fail(message.stopped ? new StoppedError(BROWSER_MESSAGES.stopped) : new Error(message.message));
      answers.delete(message.id);
    } else if (message.type === 'forgotten') {
      worker?.terminate();
      worker = null;
      update({ status: 'absent' });
    }
  }

  function ensureWorker(): WorkerLike {
    if (worker) return worker;
    const w = makeWorker();
    w.onmessage = (event) => onReply(event.data);
    // a worker that dies (out of GPU memory, a lost device) takes the model with it
    w.onerror = () => {
      worker = null;
      update({ status: 'error', message: BROWSER_MESSAGES.crashed });
      settleLoad(new Error(BROWSER_MESSAGES.crashed));
      for (const a of answers.values()) a.fail(new Error(BROWSER_MESSAGES.crashed));
      answers.clear();
    };
    worker = w;
    return w;
  }

  // Whether the model is in the cache already (not started).
  async function check(): Promise<BrowserModelState> {
    if (state.status === 'off' || state.status === 'unsupported') return state;
    if (state.status === 'downloading' || state.status === 'starting' || state.status === 'ready') return state;
    const cache = await openCache(cacheName);
    const here = cache ? await isCached(base, cache).catch(() => false) : false;
    update({ status: here ? 'cached' : 'absent' });
    return state;
  }

  // Download (or read from the cache) and start the model; resolves once it is ready.
  function load(): Promise<void> {
    if (state.status === 'off' || state.status === 'unsupported') return Promise.reject(new Error(BROWSER_MESSAGES.notReady));
    if (state.status === 'ready') return Promise.resolve();
    const done = new Promise<void>((resolve, reject) => loadWaiters.push({ done: resolve, fail: reject }));
    if (state.status !== 'downloading' && state.status !== 'starting') {
      update(state.status === 'cached' ? { status: 'starting' } : { status: 'downloading', loaded: 0, total: null });
      ensureWorker().postMessage({ type: 'load', base, cacheName });
    }
    return done;
  }

  // One answer at a time, in order. Starts the model from the cache when it is there but not started yet.
  function generate(text: string, { signal, onText, maxTokens = MAX_TOKENS }: GenerateOptions = {}): Promise<GenerationResult> {
    const job = queue.then(async () => {
      if (signal?.aborted) throw new StoppedError(BROWSER_MESSAGES.stopped);
      if (state.status !== 'ready') {
        if (state.status !== 'cached' && state.status !== 'starting') throw new Error(BROWSER_MESSAGES.notReady);
        await load();
      }
      const id = nextId++;
      const w = ensureWorker();
      return new Promise<GenerationResult>((resolve, reject) => {
        const stop = () => w.postMessage({ type: 'stop', id });
        signal?.addEventListener('abort', stop, { once: true });
        answers.set(id, {
          done: (r) => {
            signal?.removeEventListener('abort', stop);
            resolve(r);
          },
          fail: (e) => {
            signal?.removeEventListener('abort', stop);
            reject(e);
          },
          onText,
        });
        w.postMessage({ type: 'generate', id, text, maxTokens });
      });
    });
    queue = job.catch(() => undefined);
    return job;
  }

  // Take the model out of this tab's GPU and end its worker, so another model can use the memory. The files stay in
  // the cache, so the next load starts it from there. Whatever the worker was doing (a download, a start, an answer)
  // stops, and its callers get a StoppedError.
  function unload(): Promise<void> {
    const w = worker;
    if (!w) return Promise.resolve();
    worker = null;
    const stopped = new StoppedError(BROWSER_MESSAGES.stopped);
    settleLoad(stopped);
    for (const a of answers.values()) a.fail(stopped);
    answers.clear();
    update({ status: 'checking' });
    return new Promise<void>((resolve) => {
      const end = () => {
        clearTimeout(timer);
        w.onmessage = null;
        w.onerror = null;
        w.terminate();
        resolve();
      };
      const timer = setTimeout(end, unloadWaitMs);
      w.onmessage = (event) => {
        if (event.data.type === 'unloaded') end();
      };
      w.onerror = end;
      w.postMessage({ type: 'unload' });
    }).then(async () => {
      await check();
    });
  }

  return {
    check,
    load,
    generate,
    unload,
    // whether a worker (and so maybe a model on the GPU) is there
    holdsWorker: () => worker !== null,
    stopDownload() {
      worker?.postMessage({ type: 'stop-download' });
    },
    // take the model out of this tab and the browser's cache
    forget() {
      if (worker) worker.postMessage({ type: 'forget', cacheName });
      else void deleteCache(cacheName).then(() => update({ status: 'absent' }));
    },
    snapshot: () => state,
    subscribe(fn: () => void) {
      listeners.add(fn);
      return () => {
        listeners.delete(fn);
      };
    },
  };
}

export type BrowserModelStatus = ReturnType<typeof createBrowserModelStatus>;

export function useBrowserModel(store: BrowserModelStatus): BrowserModelState {
  return useSyncExternalStore(store.subscribe, store.snapshot, store.snapshot);
}
