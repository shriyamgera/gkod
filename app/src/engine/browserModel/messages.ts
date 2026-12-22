// What the page and the model's worker say to each other.

export type GenerationResult = { text: string; tokens: number; promptTokens: number; finish: 'stop' | 'length'; ms: number };

export type BrowserWorkerRequest =
  // download (or read from the browser's cache) and start the model
  | { type: 'load'; base: string; cacheName: string }
  | { type: 'stop-download' }
  | { type: 'generate'; id: number; text: string; maxTokens: number }
  | { type: 'stop'; id: number }
  // take the model out of the GPU and the browser's cache
  | { type: 'forget'; cacheName: string }
  // take the model out of the GPU only; the files stay in the cache
  | { type: 'unload' };

export type BrowserWorkerReply =
  | { type: 'progress'; loaded: number; total: number | null }
  | { type: 'starting' }
  | { type: 'ready'; gpu: string }
  | { type: 'load-failed'; message: string; stopped: boolean }
  | { type: 'text'; id: number; text: string; tokens: number }
  | { type: 'done'; id: number; result: GenerationResult }
  | { type: 'failed'; id: number; message: string; stopped: boolean }
  | { type: 'forgotten' }
  | { type: 'unloaded' };
