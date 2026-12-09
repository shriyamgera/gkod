// The light parts of the browser model, which the page itself imports: the page never loads ONNX Runtime, only the
// model's worker does.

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
