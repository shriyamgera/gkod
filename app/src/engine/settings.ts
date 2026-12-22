import { useSyncExternalStore } from 'react';
import type { EngineId } from './types';

export const DEFAULT_CLAUDE_MODEL = 'sonnet';
export const DEFAULT_GKOD_MODEL = 'gkod';
export const DEFAULT_BROWSER_MODEL = 'gkod-browser';
export const ENGINE_STORAGE_KEY = 'gkod.engine';

type StorageLike = Pick<Storage, 'getItem' | 'setItem'>;

type State = { engine: EngineId; models: Record<EngineId, string> };

function attempt<T>(action: () => T, fallback: T): T {
  try {
    return action();
  } catch {
    return fallback;
  }
}

// The chosen models are kept in memory only; a new visit starts on the defaults. The chosen engine is also
// copied to this tab's sessionStorage, like the parts, so a reload keeps it.
export function createSettings(getStorage: () => StorageLike | null = () => null) {
  const listeners = new Set<() => void>();
  const saved = attempt(() => getStorage()?.getItem(ENGINE_STORAGE_KEY), null);
  let state: State = {
    // our model in this browser unless this tab chose another engine; an engine the site no longer has falls back too
    engine: saved === 'claude-code' || saved === 'gkod' ? saved : 'browser',
    models: { browser: DEFAULT_BROWSER_MODEL, 'claude-code': DEFAULT_CLAUDE_MODEL, gkod: DEFAULT_GKOD_MODEL },
  };

  function update(next: State) {
    state = next;
    listeners.forEach((listener) => listener());
  }

  return {
    engine: () => state.engine,
    setEngine(engine: EngineId) {
      if (engine === state.engine) return;
      attempt(() => getStorage()?.setItem(ENGINE_STORAGE_KEY, engine), undefined);
      update({ ...state, engine });
    },
    // the model chosen for an engine; the engine in use when none is named
    model: (engine: EngineId = state.engine) => state.models[engine],
    setModel(id: string, engine: EngineId = state.engine) {
      if (!id || id === state.models[engine]) return;
      update({ ...state, models: { ...state.models, [engine]: id } });
    },
    snapshot: () => state,
    subscribe(fn: () => void) {
      listeners.add(fn);
      return () => {
        listeners.delete(fn);
      };
    },
  };
}

export const engineSettings = createSettings(() => (typeof window === 'undefined' ? null : window.sessionStorage));

export function useEngineModel(engine: EngineId): string {
  const read = () => engineSettings.model(engine);
  return useSyncExternalStore(engineSettings.subscribe, read, read);
}

export function useEngineChoice(): EngineId {
  return useSyncExternalStore(engineSettings.subscribe, engineSettings.engine, engineSettings.engine);
}
