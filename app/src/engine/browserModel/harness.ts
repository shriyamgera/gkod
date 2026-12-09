import { promptText } from './chat';
import { downloadModel } from './download';
import { BrowserModel } from './runner';

// The scoring harness's hooks (app/harness/onnx.html, a dev-only page; e2e/onnx/answer.mjs drives it). Not part of
// the site's build.

type Harness = {
  load(base: string): Promise<{ ms: number; gpu: string }>;
  promptText(system: string, user: string): string;
  encode(text: string): number[];
  generate(text: string, maxTokens: number): Promise<{ text: string; tokens: number; promptTokens: number; finish: string; ms: number }>;
};

declare global {
  interface Window {
    gkodHarness?: Harness;
  }
}

let model: BrowserModel | null = null;

function loaded(): BrowserModel {
  if (!model) throw new Error('Load the model first.');
  return model;
}

window.gkodHarness = {
  async load(base) {
    const started = performance.now();
    model = await BrowserModel.load(await downloadModel(base));
    const adapter = await (navigator as Navigator & { gpu?: { requestAdapter(): Promise<{ info?: { vendor?: string; architecture?: string } } | null> } }).gpu?.requestAdapter();
    const info = adapter?.info;
    return { ms: Math.round(performance.now() - started), gpu: info ? `${info.vendor ?? ''} ${info.architecture ?? ''}`.trim() : 'unknown' };
  },
  promptText,
  encode: (text) => loaded().encode(text),
  async generate(text, maxTokens) {
    const g = await loaded().generate(text, { maxTokens });
    return { text: g.text, tokens: g.tokens, promptTokens: g.promptTokens, finish: g.finish, ms: g.ms };
  },
};

document.body.dataset.ready = '1';
