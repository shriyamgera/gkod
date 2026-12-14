import { useCallback, useEffect, useRef, useState } from 'react';
import { pairingStore } from '../engine';
import { type Failure, type FigurineClient, type JobStatus } from './api';
import { type StepMarks, trackSteps } from './progress';
import { jobMemory, meshes } from './store';

export const POLL_MS = 2000;
export const RETRY_MS = 5000;

export type JobView = {
  status: JobStatus | null;
  // a problem asking the bridge; polling goes on after a lost connection, not after a turned-down code
  problem: Failure | null;
  marks: StepMarks;
  // ms since the job started, counted on between answers
  elapsedMs: number;
  mesh: ArrayBuffer | null;
  meshProblem: Failure | null;
  stopping: boolean;
};

/** Follows one figurine job on the bridge: polls its status, then fetches its mesh once it is done. */
export function useJob(client: FigurineClient, jobId: string) {
  const [view, setView] = useState<JobView>(() => ({
    status: null,
    problem: null,
    marks: jobMemory.get(jobId)?.marks ?? {},
    elapsedMs: 0,
    mesh: meshes.get(jobId) ?? null,
    meshProblem: null,
    stopping: false,
  }));
  const [round, setRound] = useState(0);
  const base = useRef<{ ms: number; at: number } | null>(null);
  const marks = useRef<StepMarks>(view.marks);

  // asks again from the start, e.g. after a new pairing code
  const again = useCallback(() => setRound((n) => n + 1), []);

  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const controller = new AbortController();

    async function poll() {
      const answer = await client.status(jobId, controller.signal);
      if (!alive) return;
      if (!answer.ok) {
        // a code the bridge turned down is not kept, so it is not sent again
        if (answer.problem === 'bad-pairing') pairingStore.forget();
        setView((now) => ({ ...now, problem: answer }));
        // a lost bridge may come back; a turned-down code or a forgotten job will not
        if (answer.problem === 'no-bridge' || answer.problem === 'other') timer = setTimeout(poll, RETRY_MS);
        return;
      }
      const status = answer.status;
      base.current = { ms: status.ms, at: performance.now() };
      const tracked = trackSteps(marks.current, status);
      if (JSON.stringify(tracked) !== JSON.stringify(marks.current)) {
        marks.current = tracked;
        jobMemory.update(jobId, { marks: tracked });
      }
      if (status.state !== 'running') jobMemory.update(jobId, { ended: status.state, tookMs: status.ms });
      setView((now) => ({ ...now, status, problem: null, marks: tracked, elapsedMs: status.ms, stopping: now.stopping && status.state === 'running' }));
      if (status.state === 'running') timer = setTimeout(poll, POLL_MS);
      else if (status.state === 'done' && !meshes.has(jobId)) void fetchMesh();
    }

    async function fetchMesh() {
      const got = await client.result(jobId);
      if (!alive) return;
      if (got.ok) {
        meshes.set(jobId, got.stl);
        setView((now) => ({ ...now, mesh: got.stl, meshProblem: null }));
      } else {
        setView((now) => ({ ...now, meshProblem: got }));
      }
    }

    void poll();
    // the clock on screen moves every second between answers
    const tick = setInterval(() => {
      const from = base.current;
      if (!from) return;
      setView((now) => (now.status?.state === 'running' ? { ...now, elapsedMs: from.ms + (performance.now() - from.at) } : now));
    }, 1000);
    return () => {
      alive = false;
      controller.abort();
      clearTimeout(timer);
      clearInterval(tick);
    };
  }, [client, jobId, round]);

  async function stop(): Promise<Failure | null> {
    setView((now) => ({ ...now, stopping: true }));
    const answer = await client.cancel(jobId);
    if (!answer.ok) {
      setView((now) => ({ ...now, stopping: false }));
      return answer;
    }
    again();
    return null;
  }

  return { view, stop, again };
}
