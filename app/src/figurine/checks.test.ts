import type { Report } from '@gkod/checks';
import { describe, expect, it } from 'vitest';
import type { CheckReply, CheckRequest } from './check-worker';
import { type CheckWorkerLike, createFigurineChecker } from './checks';

const bed = { x: 220, y: 220, z: 250 };
const report = (ms: number) => ({ ok: true, results: [], ms, stats: { triangles: 1, volume: 1, size: [1, 1, 1], min: [0, 0, 0] } }) as Report;

// A worker that answers only when told to, so the order of answers is up to the test.
class FakeWorker implements CheckWorkerLike {
  sent: CheckRequest[] = [];
  terminated = false;
  onmessage: ((event: MessageEvent<CheckReply>) => void) | null = null;
  onerror: ((event: ErrorEvent) => void) | null = null;
  postMessage(message: CheckRequest) {
    this.sent.push(message);
  }
  terminate() {
    this.terminated = true;
  }
  answer(reply: CheckReply) {
    this.onmessage?.({ data: reply } as MessageEvent<CheckReply>);
  }
}

describe('the figurine checker', () => {
  it('gives each check its report, and only the newest counts', async () => {
    const workers: FakeWorker[] = [];
    const checker = createFigurineChecker(() => {
      const made = new FakeWorker();
      workers.push(made);
      return made;
    });
    const first = checker.check(new ArrayBuffer(8), bed);
    const second = checker.check(new ArrayBuffer(8), bed);
    // the older one gives way at once
    expect(await first).toBeNull();
    const [worker] = workers;
    expect(worker!.sent.map((sent) => sent.id)).toEqual([1, 2]);
    expect(worker!.sent[1]!.bed).toEqual(bed);
    worker!.answer({ id: 1, ok: true, report: report(1) });
    worker!.answer({ id: 2, ok: true, report: report(2) });
    expect((await second)?.ms).toBe(2);
    expect(workers).toHaveLength(1);
  });

  it('gives no report when the checks fail or the worker breaks, then starts a new worker', async () => {
    const workers: FakeWorker[] = [];
    const checker = createFigurineChecker(() => {
      const made = new FakeWorker();
      workers.push(made);
      return made;
    });
    const failed = checker.check(new ArrayBuffer(8), bed);
    workers[0]!.answer({ id: 1, ok: false, error: 'Expected nine numbers per triangle' });
    expect(await failed).toBeNull();
    const broken = checker.check(new ArrayBuffer(8), bed);
    workers[0]!.onerror?.({} as ErrorEvent);
    expect(await broken).toBeNull();
    expect(workers[0]!.terminated).toBe(true);
    void checker.check(new ArrayBuffer(8), bed);
    expect(workers).toHaveLength(2);
    checker.stop();
    expect(workers[1]!.terminated).toBe(true);
  });
});
