// The browser copy of our model the site downloads: picked by the rule logged in ml/PICK_RULE.md (9 Dec) from the
// exports of ml/scripts/export-onnx.sh. The address comes from the build (VITE_GKOD_BROWSER_MODEL, a Hugging Face
// repo's resolve/main/ URL); with none, the engine is not offered.
export const BROWSER_MODEL = {
  id: 'gkod-browser',
  label: 'GKod 1.5B (8-bit browser copy)',
  base: (import.meta.env.VITE_GKOD_BROWSER_MODEL as string | undefined) ?? '',
  // a new copy gets a new name, so a browser never mixes the files of two copies
  cacheName: 'gkod-model-run1-s699-int8',
  // model.onnx 5ccea552…, model.onnx.data 659b269b…, and the tokenizer and config files
  bytes: 1_908_318_598,
} as const;

// The untrained model our fine-tuning started from, Qwen2.5-Coder-1.5B-Instruct, exported the same way (same
// builder, same 8-bit weights, the same genai_config.json and tokenizer.json), for the before and after screen. Its
// address comes from VITE_GKOD_BASE_MODEL; with none, that screen shows saved answers only.
export const BASE_MODEL = {
  id: 'qwen-base-browser',
  label: 'Qwen2.5-Coder-1.5B-Instruct (untrained, 8-bit browser copy)',
  base: (import.meta.env.VITE_GKOD_BASE_MODEL as string | undefined) ?? '',
  cacheName: 'gkod-model-qwen-base-int8',
  // model.onnx e6d14f6b…, model.onnx.data 4d422e8a…, and the tokenizer and config files
  bytes: 1_908_318_562,
} as const;

export function sizeText(bytes: number): string {
  return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB`;
}
