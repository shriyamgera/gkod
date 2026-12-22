import { useSyncExternalStore } from 'react';

export const PAIRING_STORAGE_KEY = 'gkod.bridgePairing';

export type StorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

type Snapshot = { key: string | null; remembered: boolean };

// Private windows and blocked site data can make any storage call throw, so each one is guarded.
function attempt<T>(action: () => T, fallback: T): T {
  try {
    return action();
  } catch {
    return fallback;
  }
}

// The value lives in memory. Only when the visitor ticks "remember" is it also written to storage, under its own
// storage key. It keeps the Claude Code bridge's pairing code.
export function createKeyStore(getStorage: () => StorageLike | null, storageKey: string) {
  const listeners = new Set<() => void>();
  let snapshot: Snapshot | null = null;

  const storage = () => attempt(getStorage, null);

  function current(): Snapshot {
    if (!snapshot) {
      const saved = attempt(() => storage()?.getItem(storageKey) ?? null, null);
      snapshot = saved ? { key: saved, remembered: true } : { key: null, remembered: false };
    }
    return snapshot;
  }

  function update(next: Snapshot) {
    snapshot = next;
    listeners.forEach((listener) => listener());
  }

  function forget() {
    attempt(() => storage()?.removeItem(storageKey), undefined);
    update({ key: null, remembered: false });
  }

  function set(key: string, remember: boolean) {
    const clean = key.trim();
    if (!clean) return forget();
    let remembered = false;
    if (remember) {
      remembered = attempt(() => {
        const target = storage();
        target?.setItem(storageKey, clean);
        return target !== null;
      }, false);
    } else {
      attempt(() => storage()?.removeItem(storageKey), undefined);
    }
    update({ key: clean, remembered });
  }

  return {
    get: () => current().key,
    set,
    forget,
    isRemembered: () => current().remembered,
    snapshot: current,
    subscribe(fn: () => void) {
      listeners.add(fn);
      return () => {
        listeners.delete(fn);
      };
    },
  };
}

const local = () => (typeof window === 'undefined' ? null : window.localStorage);
const tab = () => (typeof window === 'undefined' ? null : window.sessionStorage);

// Earlier versions could keep a Gemini key on the device. The site no longer uses one, so a saved key is taken out.
export const OLD_KEY_STORAGE_KEY = 'gkod.geminiKey';
export function forgetOldKey(getShared: () => StorageLike | null) {
  attempt(() => getShared()?.removeItem(OLD_KEY_STORAGE_KEY), undefined);
}
forgetOldKey(local);

// The pairing code is never saved on the device. Every page on the same web address shares localStorage and passes
// the bridge's Origin check: all of the account's GitHub Pages sites, or any project served on the same localhost
// port. So "remember" keeps it in this tab's own storage only, through reloads, until the tab is closed. A code an
// earlier version saved on the device is taken out.
export function createPairingStore(getTab: () => StorageLike | null, getShared: () => StorageLike | null) {
  attempt(() => getShared()?.removeItem(PAIRING_STORAGE_KEY), undefined);
  return createKeyStore(getTab, PAIRING_STORAGE_KEY);
}

export const pairingStore = createPairingStore(tab, local);

export function usePairingCode(): { key: string | null; remembered: boolean } {
  return useSyncExternalStore(pairingStore.subscribe, pairingStore.snapshot, pairingStore.snapshot);
}
