import { describe, expect, it } from 'vitest';
import type { BridgeHealth, BridgeState } from '../engine';
import { DEFAULT_SETTINGS } from './engines';
import { localEngine } from './LocalEngine';
import { pictureFileProblem, pictureSizeProblem, PICTURE_MESSAGES, sendSize } from './picture';
import { viewsToSend } from './startJob';
import { createJobMemory, type Draft, JOBS_KEY, type SavedJob, titleFrom } from './store';

class FakeStorage {
  items = new Map<string, string>();
  getItem = (key: string) => this.items.get(key) ?? null;
  setItem = (key: string, value: string) => void this.items.set(key, value);
  removeItem = (key: string) => void this.items.delete(key);
}

const job = (jobId: string, startedAt: number, change: Partial<SavedJob> = {}): SavedJob => ({
  jobId,
  title: 'Bird',
  fromPicture: false,
  pictureName: 'bird.png',
  thumb: null,
  settings: DEFAULT_SETTINGS,
  views: [],
  startedAt,
  marks: {},
  ...change,
});

function health(figurine: Partial<BridgeHealth['figurine']> = {}): BridgeHealth {
  return {
    claudeFound: true,
    claudeVersion: null,
    loggedIn: true,
    toolsFound: true,
    busy: false,
    figurine: { ready: true, views: false, busy: false, engines: null, ...figurine },
  };
}

describe('titles', () => {
  it('names the figurine from the first sentence of the words', () => {
    expect(titleFrom('a round clay bird riding a wooden sled')).toBe('Round clay bird riding a wooden sled');
    expect(titleFrom('The owl. It wears glasses')).toBe('Owl');
    expect(titleFrom('   ')).toBe('Your figurine');
    expect(titleFrom('a very long description of a sleepy fox curled up in a teacup on a saucer')).toBe('Very long description of a sleepy fox…');
  });
});

describe('remembered jobs', () => {
  it('keeps the newest five on the device and finds the latest one still on the bridge', () => {
    const storage = new FakeStorage();
    let now = 10 * 3600_000;
    const memory = createJobMemory(() => storage, () => now);
    for (let i = 0; i < 7; i++) memory.save(job(`job${i}`, now - (7 - i) * 1000));
    expect(JSON.parse(storage.items.get(JOBS_KEY)!)).toHaveLength(5);
    expect(memory.get('job6')?.title).toBe('Bird');
    expect(memory.get('job0')).toBeUndefined();
    expect(memory.latest()?.jobId).toBe('job6');

    memory.update('job6', { ended: 'cancelled' });
    expect(memory.latest()?.jobId).toBe('job5');
    // an hour after a job, the bridge has forgotten it
    now += 2 * 3600_000;
    expect(memory.latest()).toBeUndefined();
  });

  it('works without storage', () => {
    const memory = createJobMemory(() => {
      throw new Error('SecurityError');
    });
    memory.save(job('a', 0));
    expect(memory.get('a')).toBeUndefined();
    expect(memory.latest()).toBeUndefined();
  });
});

describe('the local engine', () => {
  it('is ready only when the bridge answers and has a figurine engine', () => {
    const found = (h: BridgeHealth): BridgeState => ({ status: 'found', health: h });
    expect(localEngine(found(health()), false)).toEqual({ kind: 'ready', busy: false });
    expect(localEngine(found(health({ busy: true })), false)).toEqual({ kind: 'ready', busy: true });
    expect(localEngine(found(health({ ready: false })), true)).toEqual({ kind: 'not-set-up' });
    expect(localEngine({ status: 'checking' }, true)).toEqual({ kind: 'checking' });
  });

  it('tells a visitor of the public site that figurines need it, and offers the owner a look', () => {
    expect(localEngine({ status: 'unknown' }, false)).toEqual({ kind: 'not-looked', canLook: false });
    expect(localEngine({ status: 'unknown' }, true)).toEqual({ kind: 'not-looked', canLook: true });
    expect(localEngine({ status: 'absent' }, false)).toEqual({ kind: 'absent', canLook: false });
  });
});

describe('extra views', () => {
  const pic = { base64: 'A', mimeType: 'image/png' as const, width: 512, height: 512, name: 'v.png', url: 'data:,' };
  const draft = (engine: 'trellis' | 'hunyuan'): Draft => ({
    prompt: '',
    picture: pic,
    views: { back: pic, right: pic },
    settings: { ...DEFAULT_SETTINGS, engine },
  });
  const engines = [
    { name: 'trellis', views: false },
    { name: 'hunyuan', views: true },
  ];

  it('go only to an engine that reads them', () => {
    expect(viewsToSend(draft('hunyuan'), health({ engines }))).toEqual(['back', 'right']);
    expect(viewsToSend(draft('trellis'), health({ engines }))).toEqual([]);
    // a bridge that names no engines says for its one engine
    expect(viewsToSend(draft('trellis'), health({ views: true }))).toEqual(['back', 'right']);
    expect(viewsToSend(draft('trellis'), health({ views: false }))).toEqual([]);
  });
});

describe('pictures', () => {
  it('turns away files that are no picture, empty or too big', () => {
    expect(pictureFileProblem({ size: 100, type: 'application/pdf' })).toBe(PICTURE_MESSAGES.notImage);
    expect(pictureFileProblem({ size: 0, type: 'image/png' })).toBe(PICTURE_MESSAGES.unreadable);
    expect(pictureFileProblem({ size: 30 * 1024 * 1024, type: 'image/jpeg' })).toBe(PICTURE_MESSAGES.tooBig);
    expect(pictureFileProblem({ size: 1000, type: 'image/png' })).toBeNull();
    expect(pictureSizeProblem(63, 500)).toBe(PICTURE_MESSAGES.tooSmall);
    expect(pictureSizeProblem(64, 64)).toBeNull();
  });

  it('sends at most 2048 pixels on the long side and never under 64 on the short one', () => {
    expect(sendSize(4000, 3000)).toEqual({ width: 2048, height: 1536 });
    expect(sendSize(800, 600)).toEqual({ width: 800, height: 600 });
    expect(sendSize(4096, 80)).toEqual({ width: 3277, height: 64 });
  });
});
