import { configFrom, type ModelFiles } from './config';

// The model's files from a folder URL (a Hugging Face model repo's resolve/main/ URL, or a local server for the
// scoring harness). The weights come in pieces so a progress bar can show them arriving. With a cache (the browser's
// Cache Storage), files already there are read from it and new ones are put in it, so the next visit needs no
// download.

export type Progress = (loaded: number, total: number | null) => void;

export const GRAPH = 'model.onnx';
export const WEIGHTS = 'model.onnx.data';
const FILES = ['genai_config.json', 'tokenizer.json', 'tokenizer_config.json', GRAPH, WEIGHTS];

type Deps = { fetch?: typeof fetch; signal?: AbortSignal; onProgress?: Progress; cache?: Cache | null };

function folderOf(base: string): string {
  return base.endsWith('/') ? base : `${base}/`;
}

async function bytes(url: string, { fetch: get = globalThis.fetch, signal, onProgress, cache }: Deps): Promise<Uint8Array> {
  const hit = cache ? await cache.match(url) : undefined;
  if (hit) {
    const all = new Uint8Array(await hit.arrayBuffer());
    onProgress?.(all.byteLength, all.byteLength);
    return all;
  }
  const response = await get(url, { signal });
  if (!response.ok || !response.body) throw new Error(`Could not fetch ${url} (${response.status}).`);
  const header = Number(response.headers.get('content-length'));
  const total = Number.isFinite(header) && header > 0 ? header : null;
  const reader = response.body.getReader();
  const parts: Uint8Array[] = [];
  let loaded = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    loaded += value.byteLength;
    onProgress?.(loaded, total);
  }
  const all = new Uint8Array(loaded);
  let at = 0;
  for (const p of parts) {
    all.set(p, at);
    at += p.byteLength;
  }
  if (cache) {
    // a full disk or a private window refuses; the model still runs, it is just fetched again next time
    try {
      await cache.put(url, new Response(all, { headers: { 'Content-Length': String(all.byteLength) } }));
    } catch {}
  }
  return all;
}

async function json(url: string, deps: Deps): Promise<Record<string, unknown>> {
  return JSON.parse(new TextDecoder().decode(await bytes(url, { ...deps, onProgress: undefined }))) as Record<string, unknown>;
}

export async function downloadModel(base: string, deps: Deps = {}): Promise<ModelFiles> {
  const folder = folderOf(base);
  const [genai, tokenizer, tokenizerConfig, graph] = await Promise.all([
    json(`${folder}genai_config.json`, deps),
    json(`${folder}tokenizer.json`, deps),
    json(`${folder}tokenizer_config.json`, deps),
    bytes(`${folder}${GRAPH}`, { ...deps, onProgress: undefined }),
  ]);
  const weights = await bytes(`${folder}${WEIGHTS}`, deps);
  return { graph, weights, weightsName: WEIGHTS, tokenizer, tokenizerConfig, config: configFrom(genai) };
}

// Whether every file of the model is in the cache already.
export async function isCached(base: string, cache: Cache): Promise<boolean> {
  const folder = folderOf(base);
  const hits = await Promise.all(FILES.map((name) => cache.match(`${folder}${name}`)));
  return hits.every(Boolean);
}
