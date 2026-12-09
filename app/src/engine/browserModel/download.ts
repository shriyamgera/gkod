import { configFrom, type ModelFiles } from './runner';

// The model's files from a folder URL (a Hugging Face model repo's resolve/main/ URL, or a local server for the
// scoring harness). The weights come in pieces so a progress bar can show them arriving.

export type Progress = (loaded: number, total: number | null) => void;

export const GRAPH = 'model.onnx';
export const WEIGHTS = 'model.onnx.data';

type Deps = { fetch?: typeof fetch; signal?: AbortSignal; onProgress?: Progress };

async function bytes(url: string, { fetch: get = globalThis.fetch, signal, onProgress }: Deps): Promise<Uint8Array> {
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
  return all;
}

async function json(url: string, { fetch: get = globalThis.fetch, signal }: Deps): Promise<Record<string, unknown>> {
  const response = await get(url, { signal });
  if (!response.ok) throw new Error(`Could not fetch ${url} (${response.status}).`);
  return (await response.json()) as Record<string, unknown>;
}

export async function downloadModel(base: string, deps: Deps = {}): Promise<ModelFiles> {
  const folder = base.endsWith('/') ? base : `${base}/`;
  const [genai, tokenizer, tokenizerConfig, graph] = await Promise.all([
    json(`${folder}genai_config.json`, deps),
    json(`${folder}tokenizer.json`, deps),
    json(`${folder}tokenizer_config.json`, deps),
    bytes(`${folder}${GRAPH}`, { ...deps, onProgress: undefined }),
  ]);
  const weights = await bytes(`${folder}${WEIGHTS}`, deps);
  return { graph, weights, weightsName: WEIGHTS, tokenizer, tokenizerConfig, config: configFrom(genai) };
}
