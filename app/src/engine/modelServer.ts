import { useSyncExternalStore } from 'react';

// The GKod API on the owner's own Mac, with our fine-tuned model behind POST /make (see api/ and
// ml/scripts/serve-model.sh). It answers only on this address.
export const API_URL = 'http://127.0.0.1:8000';
export const MODEL_SEEN_KEY = 'gkod.modelSeen';
const STATUS_TIMEOUT_MS = 2500;

// model: the adapter's name the API reports; ready: its model server answers; busy: working on another part
export type ModelHealth = { model: string; on: boolean; ready: boolean; busy: boolean };

export type ModelState = { status: 'unknown' | 'checking' | 'absent' } | { status: 'found'; health: ModelHealth };

type StorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

function attempt<T>(action: () => T, fallback: T): T {
  try {
    return action();
  } catch {
    return fallback;
  }
}

// GET /make on the API. Anything but a well-formed answer counts as no API.
export async function fetchModelHealth(
  send: typeof fetch = (input, init) => globalThis.fetch(input, init),
  base = API_URL,
  timeoutMs = STATUS_TIMEOUT_MS,
): Promise<ModelHealth | null> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await send(`${base}/make`, { signal: controller.signal, cache: 'no-store' });
    if (!response.ok) return null;
    const data = (await response.json()) as Record<string, unknown> | null;
    if (!data || typeof data.model !== 'string' || typeof data.on !== 'boolean') return null;
    return { model: data.model, on: data.on, ready: data.ready === true, busy: data.busy === true };
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

type Deps = {
  fetch?: typeof fetch;
  getStorage?: () => StorageLike | null;
  isLocalPage?: () => boolean;
  ownerAsked?: () => boolean;
  base?: string;
};

const localPage = () =>
  typeof window !== 'undefined' && ['localhost', '127.0.0.1'].includes(window.location.hostname);

// the same address word as the bridge: the owner opens the public site with ?bridge to be offered the tools on this Mac
const askedInAddress = () =>
  typeof window !== 'undefined' && attempt(() => new URLSearchParams(window.location.search).has('bridge'), false);

// Whether the GKod API with our model answers on this computer. Like the bridge, the public site does not look on
// its own (Chrome asks the visitor before a public page reaches this computer): only this computer's own pages, a
// browser that found it before, or the owner opening the site with ?bridge.
export function createModelStatus({
  fetch: send,
  getStorage = () => null,
  isLocalPage = localPage,
  ownerAsked = askedInAddress,
  base = API_URL,
}: Deps = {}) {
  const listeners = new Set<() => void>();
  let state: ModelState = { status: 'unknown' };
  let running: Promise<ModelState> | null = null;

  function update(next: ModelState) {
    state = next;
    listeners.forEach((listener) => listener());
  }

  async function check(): Promise<ModelState> {
    if (running) return running;
    update({ status: 'checking' });
    running = (async () => {
      const health = await fetchModelHealth(send, base);
      const next: ModelState = health ? { status: 'found', health } : { status: 'absent' };
      if (health) attempt(() => getStorage()?.setItem(MODEL_SEEN_KEY, '1'), undefined);
      update(next);
      running = null;
      return next;
    })();
    return running;
  }

  const mayLookOnItsOwn = () => isLocalPage() || attempt(() => getStorage()?.getItem(MODEL_SEEN_KEY) === '1', false);

  return {
    snapshot: () => state,
    check,
    mayLookOnItsOwn,
    mayOffer: () => mayLookOnItsOwn() || attempt(ownerAsked, false),
    subscribe(fn: () => void) {
      listeners.add(fn);
      return () => {
        listeners.delete(fn);
      };
    },
  };
}

export const modelStatus = createModelStatus({
  getStorage: () => (typeof window === 'undefined' ? null : window.localStorage),
});

export function useModelStatus(): ModelState {
  return useSyncExternalStore(modelStatus.subscribe, modelStatus.snapshot, modelStatus.snapshot);
}
