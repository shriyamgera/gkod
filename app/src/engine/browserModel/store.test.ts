import { describe, expect, it } from 'vitest';
import { createBrowserEngine } from '../browserEngine';
import type { BrowserWorkerReply, BrowserWorkerRequest } from './messages';
import { createBrowserModelStatus, StoppedError, type WorkerLike } from './store';

class FakeWorker implements WorkerLike {
  sent: BrowserWorkerRequest[] = [];
  terminated = false;
  onmessage: ((event: MessageEvent<BrowserWorkerReply>) => void) | null = null;
  onerror: ((event: ErrorEvent) => void) | null = null;
  postMessage(message: BrowserWorkerRequest) {
    this.sent.push(message);
  }
  terminate() {
    this.terminated = true;
  }
  reply(message: BrowserWorkerReply) {
    this.onmessage?.({ data: message } as MessageEvent<BrowserWorkerReply>);
  }
}

const BASE = 'https://example.test/model/';
const FILES = ['genai_config.json', 'tokenizer.json', 'tokenizer_config.json', 'model.onnx', 'model.onnx.data'];

function fakeCache(names: string[]): Cache {
  const urls = new Set(names.map((n) => `${BASE}${n}`));
  return { match: async (url: string) => (urls.has(url) ? new Response('x') : undefined) } as unknown as Cache;
}

function setup({ cached = [] as string[], supported = true, base = BASE, unloadWaitMs = 3000 } = {}) {
  const workers: FakeWorker[] = [];
  const store = createBrowserModelStatus({
    base,
    cacheName: 'test-cache',
    supported: () => supported,
    openCache: async () => fakeCache(cached),
    deleteCache: async () => true,
    unloadWaitMs,
    makeWorker: () => {
      const w = new FakeWorker();
      workers.push(w);
      return w;
    },
  });
  return { store, workers, worker: () => workers[workers.length - 1] as FakeWorker };
}

const tick = () => new Promise((done) => setTimeout(done, 0));

describe('browser model status', () => {
  it('is off without a model address, and unsupported without WebGPU', () => {
    expect(setup({ base: '' }).store.snapshot()).toEqual({ status: 'off' });
    expect(setup({ supported: false }).store.snapshot()).toEqual({ status: 'unsupported' });
  });

  it('finds the model in the cache only when every file is there', async () => {
    expect((await setup({ cached: FILES }).store.check()).status).toBe('cached');
    expect((await setup({ cached: FILES.slice(0, 4) }).store.check()).status).toBe('absent');
  });

  it('downloads with progress, then is ready', async () => {
    const { store, worker } = setup();
    await store.check();
    const loaded = store.load();
    expect(worker().sent).toEqual([{ type: 'load', base: BASE, cacheName: 'test-cache' }]);
    worker().reply({ type: 'progress', loaded: 400, total: 1000 });
    expect(store.snapshot()).toEqual({ status: 'downloading', loaded: 400, total: 1000 });
    worker().reply({ type: 'starting' });
    expect(store.snapshot().status).toBe('starting');
    worker().reply({ type: 'ready', gpu: 'apple metal-3' });
    await expect(loaded).resolves.toBeUndefined();
    expect(store.snapshot()).toEqual({ status: 'ready', gpu: 'apple metal-3' });
  });

  it('goes back to not downloaded when the download is stopped', async () => {
    const { store, worker } = setup();
    await store.check();
    const loaded = store.load();
    store.stopDownload();
    expect(worker().sent[1]).toEqual({ type: 'stop-download' });
    worker().reply({ type: 'load-failed', message: 'aborted', stopped: true });
    await expect(loaded).rejects.toBeInstanceOf(StoppedError);
    await tick();
    expect(store.snapshot().status).toBe('absent');
  });

  it('says what failed when the download or start fails', async () => {
    const { store, worker } = setup();
    await store.check();
    const loaded = store.load();
    worker().reply({ type: 'load-failed', message: 'no WebGPU adapter', stopped: false });
    await expect(loaded).rejects.toThrow('no WebGPU adapter');
    expect(store.snapshot()).toEqual({ status: 'error', message: 'no WebGPU adapter' });
  });

  it('starts a cached model before its first answer, and passes the text along', async () => {
    const { store, worker } = setup({ cached: FILES });
    await store.check();
    const seen: number[] = [];
    const answer = store.generate('prompt', { onText: (_t, n) => seen.push(n) });
    await tick();
    expect(worker().sent[0]).toEqual({ type: 'load', base: BASE, cacheName: 'test-cache' });
    worker().reply({ type: 'ready', gpu: 'gpu' });
    await tick();
    expect(worker().sent[1]).toEqual({ type: 'generate', id: 1, text: 'prompt', maxTokens: 1024 });
    worker().reply({ type: 'text', id: 1, text: '```', tokens: 8 });
    worker().reply({ type: 'done', id: 1, result: { text: '```openscad\ncube(1);\n```', tokens: 9, promptTokens: 3, finish: 'stop', ms: 120 } });
    await expect(answer).resolves.toMatchObject({ tokens: 9, finish: 'stop' });
    expect(seen).toEqual([8]);
  });

  it('refuses to answer before the model is downloaded', async () => {
    const { store } = setup();
    await store.check();
    await expect(store.generate('prompt')).rejects.toThrow(/Download our model/);
  });

  it('stops an answer when asked', async () => {
    const { store, worker } = setup({ cached: FILES });
    await store.check();
    const load = store.load();
    worker().reply({ type: 'ready', gpu: 'gpu' });
    await load;
    const controller = new AbortController();
    const answer = store.generate('prompt', { signal: controller.signal });
    await tick();
    controller.abort();
    expect(worker().sent.at(-1)).toEqual({ type: 'stop', id: 1 });
    worker().reply({ type: 'failed', id: 1, message: 'Stopped', stopped: true });
    await expect(answer).rejects.toBeInstanceOf(StoppedError);
  });

  it('reports a worker that died', async () => {
    const { store, worker } = setup();
    await store.check();
    const loaded = store.load();
    worker().onerror?.({} as ErrorEvent);
    await expect(loaded).rejects.toThrow(/stopped working/);
    expect(store.snapshot().status).toBe('error');
  });

  it('forgets the model', async () => {
    const { store, worker } = setup({ cached: FILES });
    await store.check();
    const load = store.load();
    worker().reply({ type: 'ready', gpu: 'gpu' });
    await load;
    store.forget();
    expect(worker().sent.at(-1)).toEqual({ type: 'forget', cacheName: 'test-cache' });
    worker().reply({ type: 'forgotten' });
    expect(worker().terminated).toBe(true);
    expect(store.snapshot().status).toBe('absent');
  });
});

describe('unloading the model', () => {
  it('releases the GPU, ends the worker and keeps the files', async () => {
    const { store, worker } = setup({ cached: FILES });
    await store.check();
    const load = store.load();
    worker().reply({ type: 'ready', gpu: 'gpu' });
    await load;
    expect(store.holdsWorker()).toBe(true);
    const unloaded = store.unload();
    expect(worker().sent.at(-1)).toEqual({ type: 'unload' });
    expect(worker().terminated).toBe(false);
    worker().reply({ type: 'unloaded' });
    await unloaded;
    expect(worker().terminated).toBe(true);
    expect(store.holdsWorker()).toBe(false);
    expect(store.snapshot().status).toBe('cached');
  });

  it('stops a download or an answer on the way, and a new load makes a new worker', async () => {
    const { store, workers, worker } = setup({ unloadWaitMs: 5 });
    await store.check();
    const loading = store.load().catch((e: unknown) => e);
    worker().reply({ type: 'progress', loaded: 10, total: 100 });
    // the worker never answers: it is ended anyway after the wait
    await store.unload();
    expect(await loading).toBeInstanceOf(StoppedError);
    expect(workers[0]?.terminated).toBe(true);
    expect(store.snapshot().status).toBe('absent');
    void store.load().catch(() => undefined);
    expect(workers).toHaveLength(2);
  });

  it('fails an answer that was being written', async () => {
    const { store, worker } = setup({ cached: FILES, unloadWaitMs: 5 });
    await store.check();
    const load = store.load();
    worker().reply({ type: 'ready', gpu: 'gpu' });
    await load;
    const answer = store.generate('prompt').catch((e: unknown) => e);
    await tick();
    await store.unload();
    expect(await answer).toBeInstanceOf(StoppedError);
  });

  it('does nothing when no model was started', async () => {
    const { store, workers } = setup();
    await store.unload();
    expect(workers).toHaveLength(0);
  });
});

describe('browser engine', () => {
  it('asks for the download first', async () => {
    const { store } = setup();
    await store.check();
    const engine = createBrowserEngine({ store });
    await expect(engine.run({ kind: 'create', prompt: 'a cube' })).resolves.toMatchObject({ ok: false, problem: 'no-download' });
  });

  it('refuses a picture', async () => {
    const { store } = setup({ cached: FILES });
    await store.check();
    const engine = createBrowserEngine({ store });
    const image = { mimeType: 'image/png' as const, base64: '', width: 1, height: 1 };
    await expect(engine.run({ kind: 'create', prompt: 'a cube', image })).resolves.toMatchObject({ ok: false, problem: 'other' });
  });

  it('writes the site’s prompt in the model’s chat format and returns the code', async () => {
    const { store, worker } = setup({ cached: FILES });
    await store.check();
    const engine = createBrowserEngine({ store, now: () => 0 });
    const answer = engine.run({ kind: 'create', prompt: 'a 20 mm cube' });
    await tick();
    worker().reply({ type: 'ready', gpu: 'gpu' });
    await tick();
    const sent = worker().sent[1];
    expect(sent?.type).toBe('generate');
    const text = sent?.type === 'generate' ? sent.text : '';
    expect(text.startsWith('<|im_start|>system\n')).toBe(true);
    expect(text).toContain('a 20 mm cube<|im_end|>\n<|im_start|>assistant\n');
    worker().reply({ type: 'done', id: 1, result: { text: '```openscad\nsize = 20; // [10:1:40]\ncube(size);\n```', tokens: 20, promptTokens: 400, finish: 'stop', ms: 900 } });
    await expect(answer).resolves.toMatchObject({ ok: true, model: 'gkod-browser', code: expect.stringContaining('cube(size);') });
  });

  it('says Stopped when the visitor stops it', async () => {
    const { store, worker } = setup({ cached: FILES });
    await store.check();
    const engine = createBrowserEngine({ store });
    const controller = new AbortController();
    const answer = engine.run({ kind: 'create', prompt: 'a cube' }, { signal: controller.signal });
    await tick();
    worker().reply({ type: 'ready', gpu: 'gpu' });
    await tick();
    controller.abort();
    worker().reply({ type: 'failed', id: 1, message: 'Stopped', stopped: true });
    await expect(answer).resolves.toMatchObject({ ok: false, problem: 'cancelled' });
  });
});
