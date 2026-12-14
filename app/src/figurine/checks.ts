import type { Bed, Report } from '@gkod/checks';
import type { CheckReply, CheckRequest } from './check-worker';

export type CheckWorkerLike = {
  postMessage(message: CheckRequest, transfer: Transferable[]): void;
  terminate(): void;
  onmessage: ((event: MessageEvent<CheckReply>) => void) | null;
  onerror: ((event: ErrorEvent) => void) | null;
};

// One worker for the figurine checks. Only the newest request counts: an older one still running resolves with
// null when a newer one comes, so a height dragged quickly ends on the right report.
export function createFigurineChecker(makeWorker: () => CheckWorkerLike) {
  let worker: CheckWorkerLike | null = null;
  let nextId = 1;
  const waiting = new Map<number, (report: Report | null) => void>();

  function ensure(): CheckWorkerLike {
    if (worker) return worker;
    const made = makeWorker();
    made.onmessage = ({ data }) => {
      const done = waiting.get(data.id);
      waiting.delete(data.id);
      done?.(data.ok ? data.report : null);
    };
    // a worker that fails to load or crashes answers nothing more: everything waiting gets no report
    made.onerror = () => {
      for (const done of waiting.values()) done(null);
      waiting.clear();
      worker?.terminate();
      worker = null;
    };
    worker = made;
    return made;
  }

  return {
    // stl is handed over to the worker, so pass a copy you do not need
    check(stl: ArrayBuffer, bed: Bed): Promise<Report | null> {
      for (const done of waiting.values()) done(null);
      waiting.clear();
      const id = nextId++;
      return new Promise((resolve) => {
        waiting.set(id, resolve);
        ensure().postMessage({ id, stl, bed }, [stl]);
      });
    },
    stop() {
      for (const done of waiting.values()) done(null);
      waiting.clear();
      worker?.terminate();
      worker = null;
    },
  };
}

export const figurineChecker = createFigurineChecker(
  () => new Worker(new URL('./check-worker.ts', import.meta.url), { type: 'module' }) as unknown as CheckWorkerLike,
);
