// The prompt text our model was trained and tested with: Qwen2.5's chat format for one system message and one user
// turn, ending where the model's answer starts. The same string as the model's own chat template gives (checked
// against the Python tokenizer's output in chat.test.ts and on the practice prompts by e2e/onnx/answer.mjs).
export function promptText(system: string, user: string): string {
  return `<|im_start|>system\n${system}<|im_end|>\n<|im_start|>user\n${user}<|im_end|>\n<|im_start|>assistant\n`;
}
