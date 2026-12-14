import { useSyncExternalStore } from 'react';
import type { ViewLabel } from './api';
import { DEFAULT_SETTINGS, type FigurineSettings } from './engines';
import type { FigurinePicture } from './picture';
import type { StepMarks } from './progress';

type StorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

function attempt<T>(action: () => T, fallback: T): T {
  try {
    return action();
  } catch {
    return fallback;
  }
}

function createStore<T>(first: T) {
  let value = first;
  const listeners = new Set<() => void>();
  return {
    get: () => value,
    set(next: T) {
      value = next;
      listeners.forEach((listener) => listener());
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

// What the start screen makes: a part, as always, or a figurine. Kept in this tab, so "Change the words" comes back
// to the figurine.
export type MakeMode = 'part' | 'figurine';
const MODE_KEY = 'gkod.makeMode';
const tab = (): StorageLike | null => (typeof window === 'undefined' ? null : window.sessionStorage);
const device = (): StorageLike | null => (typeof window === 'undefined' ? null : window.localStorage);

const modeStore = createStore<MakeMode>(attempt(() => (tab()?.getItem(MODE_KEY) === 'figurine' ? 'figurine' : 'part'), 'part'));

export const makeMode = {
  get: modeStore.get,
  set(mode: MakeMode) {
    attempt(() => tab()?.setItem(MODE_KEY, mode), undefined);
    modeStore.set(mode);
  },
};

export function useMakeMode(): MakeMode {
  return useSyncExternalStore(modeStore.subscribe, modeStore.get, modeStore.get);
}

// The figurine being set up: its words, the picture, any extra views and the settings. Pictures stay in memory only.
// settings.engine counts only once picked (picked: true); until then the bridge's default engine is used.
export type Draft = {
  prompt: string;
  picture: FigurinePicture | null;
  views: Partial<Record<ViewLabel, FigurinePicture>>;
  settings: FigurineSettings;
  picked?: boolean;
};

const draftStore = createStore<Draft>({ prompt: '', picture: null, views: {}, settings: DEFAULT_SETTINGS, picked: false });

export const figurineDraft = {
  get: draftStore.get,
  update(change: Partial<Draft>) {
    draftStore.set({ ...draftStore.get(), ...change });
  },
  subscribe: draftStore.subscribe,
};

export function useDraft(): Draft {
  return useSyncExternalStore(draftStore.subscribe, draftStore.get, draftStore.get);
}

// A started job, remembered on this device so its screen still works after a reload or in a new tab: the bridge
// keeps the job, the page keeps what it needs to show it. No picture is kept, only a small copy for the screen.
export type SavedJob = {
  jobId: string;
  title: string;
  fromPicture: boolean;
  pictureName: string;
  thumb: string | null;
  settings: FigurineSettings;
  views: ViewLabel[];
  // when it started, for the start screen's note (ms since 1970)
  startedAt: number;
  marks: StepMarks;
  // set once it has ended
  ended?: 'done' | 'failed' | 'cancelled';
  tookMs?: number;
};

export const JOBS_KEY = 'gkod.figurineJobs';
const KEEP_JOBS = 5;
// the bridge forgets a finished job after an hour
const KEEP_MS = 60 * 60 * 1000;

export function createJobMemory(getStorage: () => StorageLike | null, now = () => Date.now()) {
  function read(): SavedJob[] {
    return attempt(() => {
      const parsed: unknown = JSON.parse(getStorage()?.getItem(JOBS_KEY) ?? '[]');
      return Array.isArray(parsed) ? (parsed as SavedJob[]).filter((job) => job && typeof job.jobId === 'string') : [];
    }, []);
  }
  function write(jobs: SavedJob[]) {
    attempt(() => getStorage()?.setItem(JOBS_KEY, JSON.stringify(jobs.slice(0, KEEP_JOBS))), undefined);
  }
  return {
    get: (jobId: string) => read().find((job) => job.jobId === jobId),
    save(job: SavedJob) {
      write([job, ...read().filter((other) => other.jobId !== job.jobId)]);
    },
    update(jobId: string, change: Partial<SavedJob>) {
      const jobs = read();
      const found = jobs.find((job) => job.jobId === jobId);
      if (found) write(jobs.map((job) => (job === found ? { ...job, ...change } : job)));
    },
    /** The newest job that may still be on the bridge, for the start screen. */
    latest(): SavedJob | undefined {
      return read().find((job) => now() - job.startedAt < KEEP_MS + (job.tookMs ?? 0) && job.ended !== 'cancelled' && job.ended !== 'failed');
    },
  };
}

export const jobMemory = createJobMemory(device);

// Meshes fetched from the bridge in this tab, by job.
export const meshes = new Map<string, ArrayBuffer>();

/** A title from the typed words: "a round clay bird riding a wooden sled" becomes "Round clay bird riding a wooden sled". */
export function titleFrom(prompt: string): string {
  const first = prompt.trim().split(/[\n!?;]|\.(?=\s|$)/)[0]?.trim() ?? '';
  const words = first.replace(/^(a|an|the)\s+/i, '').replace(/[,:\s]+$/, '');
  if (!words) return 'Your figurine';
  const max = 40;
  const cut = words.length > max ? `${words.slice(0, max - 1).replace(/\s+\S*$/, '')}…` : words;
  return cut.charAt(0).toUpperCase() + cut.slice(1);
}
