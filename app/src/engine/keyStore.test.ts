import { describe, expect, it, vi } from 'vitest';
import { createKeyStore, PAIRING_STORAGE_KEY, type StorageLike } from './keyStore';
import { DEFAULT_BROWSER_MODEL, DEFAULT_CLAUDE_MODEL, engineSettings } from './settings';

class FakeStorage implements StorageLike {
  items = new Map<string, string>();
  getItem(name: string) {
    return this.items.get(name) ?? null;
  }
  setItem(name: string, value: string) {
    this.items.set(name, value);
  }
  removeItem(name: string) {
    this.items.delete(name);
  }
}

const throwing: StorageLike = {
  getItem: () => {
    throw new Error('SecurityError');
  },
  setItem: () => {
    throw new Error('QuotaExceededError');
  },
  removeItem: () => {
    throw new Error('SecurityError');
  },
};

describe('the code store (the bridge pairing code)', () => {
  it('keeps the code in memory only unless remember is ticked', () => {
    const storage = new FakeStorage();
    const store = createKeyStore(() => storage, PAIRING_STORAGE_KEY);
    store.set('  ABCD-EFGH-JKMN \n', false);
    expect(store.get()).toBe('ABCD-EFGH-JKMN');
    expect(store.isRemembered()).toBe(false);
    expect(storage.items.size).toBe(0);
  });

  it('writes the code to storage when remembered, and a new page load reads it back', () => {
    const storage = new FakeStorage();
    createKeyStore(() => storage, PAIRING_STORAGE_KEY).set('ABCD-EFGH-JKMN', true);
    expect(storage.items.get(PAIRING_STORAGE_KEY)).toBe('ABCD-EFGH-JKMN');

    const reloaded = createKeyStore(() => storage, PAIRING_STORAGE_KEY);
    expect(reloaded.get()).toBe('ABCD-EFGH-JKMN');
    expect(reloaded.isRemembered()).toBe(true);
  });

  it('removes a stored code when the code is set again without remember', () => {
    const storage = new FakeStorage();
    const store = createKeyStore(() => storage, PAIRING_STORAGE_KEY);
    store.set('ABCD-EFGH-JKMP', true);
    store.set('ABCD-EFGH-JKMQ', false);
    expect(store.get()).toBe('ABCD-EFGH-JKMQ');
    expect(storage.items.size).toBe(0);
  });

  it('forget clears memory and storage', () => {
    const storage = new FakeStorage();
    const store = createKeyStore(() => storage, PAIRING_STORAGE_KEY);
    store.set('ABCD-EFGH-JKMN', true);
    store.forget();
    expect(store.get()).toBeNull();
    expect(store.isRemembered()).toBe(false);
    expect(storage.items.size).toBe(0);
    expect(createKeyStore(() => storage, PAIRING_STORAGE_KEY).get()).toBeNull();
  });

  it('treats an empty code as forget', () => {
    const storage = new FakeStorage();
    const store = createKeyStore(() => storage, PAIRING_STORAGE_KEY);
    store.set('ABCD-EFGH-JKMN', true);
    store.set('   ', true);
    expect(store.get()).toBeNull();
    expect(storage.items.size).toBe(0);
  });

  it('still works in memory when storage throws', () => {
    const store = createKeyStore(() => throwing, PAIRING_STORAGE_KEY);
    expect(store.get()).toBeNull();
    store.set('ABCD-EFGH-JKMN', true);
    expect(store.get()).toBe('ABCD-EFGH-JKMN');
    expect(store.isRemembered()).toBe(false);
    store.forget();
    expect(store.get()).toBeNull();
  });

  it('still works when reaching storage at all throws', () => {
    const store = createKeyStore(() => {
      throw new Error('SecurityError');
    }, PAIRING_STORAGE_KEY);
    store.set('ABCD-EFGH-JKMN', true);
    expect(store.get()).toBe('ABCD-EFGH-JKMN');
    expect(store.isRemembered()).toBe(false);
  });

  it('tells subscribers about changes and keeps the same snapshot between them', () => {
    const store = createKeyStore(() => new FakeStorage(), PAIRING_STORAGE_KEY);
    const listener = vi.fn();
    const stop = store.subscribe(listener);
    const before = store.snapshot();
    expect(store.snapshot()).toBe(before);
    store.set('ABCD-EFGH-JKMN', false);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(store.snapshot()).toEqual({ key: 'ABCD-EFGH-JKMN', remembered: false });
    stop();
    store.forget();
    expect(listener).toHaveBeenCalledTimes(1);
  });
});

describe('engineSettings', () => {
  it('starts on our model in this browser and tells subscribers about a change of model', () => {
    expect(engineSettings.engine()).toBe('browser');
    expect(engineSettings.model()).toBe(DEFAULT_BROWSER_MODEL);
    const listener = vi.fn();
    const stop = engineSettings.subscribe(listener);
    engineSettings.setModel('opus', 'claude-code');
    engineSettings.setModel('opus', 'claude-code');
    expect(engineSettings.model('claude-code')).toBe('opus');
    expect(listener).toHaveBeenCalledTimes(1);
    engineSettings.setModel(DEFAULT_CLAUDE_MODEL, 'claude-code');
    stop();
  });
});
