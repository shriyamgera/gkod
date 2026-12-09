import { Tokenizer } from '@huggingface/tokenizers';
import * as ort from 'onnxruntime-web/webgpu';
import wasmUrl from 'onnxruntime-web/ort-wasm-simd-threaded.asyncify.wasm?url';
import { argmaxLast } from './half';

// Our model in the visitor's browser: the ONNX copy of run 1 (4-bit weights, 16-bit activations, exported by
// onnxruntime-genai's builder for WebGPU), run by ONNX Runtime Web on the GPU, decoded greedily one token at a time,
// as the scored rows were. The cache of past keys and values stays on the GPU between steps; only the last
// position's logits come back to pick the next token.

export const MAX_TOKENS = 1024;

// What the builder writes next to the graph (genai_config.json), the parts the loop needs.
export type ModelConfig = { layers: number; kvHeads: number; headSize: number; eos: number[] };

export type ModelFiles = {
  graph: Uint8Array;
  weights: Uint8Array;
  // the file name the graph refers to for its weights
  weightsName: string;
  tokenizer: object;
  tokenizerConfig: object;
  config: ModelConfig;
};

export type Generation = { text: string; ids: number[]; promptTokens: number; tokens: number; finish: 'stop' | 'length'; ms: number };

export type GenerateOptions = { maxTokens?: number; signal?: AbortSignal; onText?: (text: string, tokens: number) => void };

export function configFrom(genai: Record<string, unknown>): ModelConfig {
  const model = genai.model as Record<string, unknown>;
  const decoder = model.decoder as Record<string, unknown>;
  const count = (name: string): number => {
    const v = decoder[name];
    if (typeof v !== 'number' || !Number.isInteger(v) || v < 1) throw new Error(`genai_config.json has no ${name}.`);
    return v;
  };
  const eos = model.eos_token_id;
  return {
    layers: count('num_hidden_layers'),
    kvHeads: count('num_key_value_heads'),
    headSize: count('head_size'),
    eos: Array.isArray(eos) ? eos : [eos as number],
  };
}

export function webgpuAvailable(): boolean {
  return typeof navigator !== 'undefined' && 'gpu' in navigator;
}

export class BrowserModel {
  private busy = false;

  private constructor(
    private readonly session: ort.InferenceSession,
    private readonly tokenizer: Tokenizer,
    readonly config: ModelConfig,
  ) {}

  static async load(files: ModelFiles): Promise<BrowserModel> {
    ort.env.wasm.wasmPaths = { wasm: wasmUrl };
    // GitHub Pages cannot send the headers threads need; the work is on the GPU anyway
    ort.env.wasm.numThreads = 1;
    const { layers } = files.config;
    const present: Record<string, 'gpu-buffer'> = {};
    for (let i = 0; i < layers; i++) {
      present[`present.${i}.key`] = 'gpu-buffer';
      present[`present.${i}.value`] = 'gpu-buffer';
    }
    const session = await ort.InferenceSession.create(files.graph, {
      executionProviders: ['webgpu'],
      externalData: [{ path: files.weightsName, data: files.weights }],
      preferredOutputLocation: present,
    });
    const tokenizer = new Tokenizer(files.tokenizer, files.tokenizerConfig);
    return new BrowserModel(session, tokenizer, files.config);
  }

  encode(text: string): number[] {
    return this.tokenizer.encode(text, { add_special_tokens: false }).ids;
  }

  decode(ids: number[]): string {
    return this.tokenizer.decode(ids, { skip_special_tokens: false });
  }

  // Greedy decoding up to maxTokens new tokens, counting the stop token, as mlx-lm's stream_generate counts them.
  async generate(prompt: string, { maxTokens = MAX_TOKENS, signal, onText }: GenerateOptions = {}): Promise<Generation> {
    if (this.busy) throw new Error('The model is already writing an answer.');
    this.busy = true;
    const started = performance.now();
    const { layers, kvHeads, headSize } = this.config;
    const eos = new Set(this.config.eos);
    const promptIds = this.encode(prompt);
    let past: Record<string, ort.Tensor> = {};
    for (let i = 0; i < layers; i++) {
      for (const kind of ['key', 'value']) past[`past_key_values.${i}.${kind}`] = new ort.Tensor('float16', new Uint16Array(0), [1, kvHeads, 0, headSize]);
    }
    const ids: number[] = [];
    let input = promptIds;
    let seen = 0;
    let made = 0;
    let finish: 'stop' | 'length' = 'length';
    try {
      while (made < maxTokens) {
        if (signal?.aborted) throw new DOMException('Stopped', 'AbortError');
        seen += input.length;
        const feeds: Record<string, ort.Tensor> = {
          input_ids: new ort.Tensor('int64', BigInt64Array.from(input, BigInt), [1, input.length]),
          attention_mask: new ort.Tensor('int64', new BigInt64Array(seen).fill(1n), [1, seen]),
          ...past,
        };
        const out = await this.session.run(feeds);
        for (const t of Object.values(past)) t.dispose();
        past = {};
        for (let i = 0; i < layers; i++) {
          for (const kind of ['key', 'value']) {
            const t = out[`present.${i}.${kind}`];
            if (!t) throw new Error(`The model gave no present.${i}.${kind}.`);
            past[`past_key_values.${i}.${kind}`] = t;
          }
        }
        const logits = out.logits;
        if (!logits) throw new Error('The model gave no logits.');
        const vocab = logits.dims[logits.dims.length - 1] ?? 0;
        const data = logits.data as ArrayLike<number>;
        const next = argmaxLast(data, vocab, data instanceof Uint16Array);
        logits.dispose();
        made += 1;
        if (eos.has(next)) {
          finish = 'stop';
          break;
        }
        ids.push(next);
        input = [next];
        if (onText && made % 8 === 0) onText(this.decode(ids), made);
      }
    } finally {
      for (const t of Object.values(past)) t.dispose();
      this.busy = false;
    }
    const text = this.decode(ids);
    return { text, ids, promptTokens: promptIds.length, tokens: made, finish, ms: Math.round(performance.now() - started) };
  }

  async dispose(): Promise<void> {
    await this.session.release();
  }
}
