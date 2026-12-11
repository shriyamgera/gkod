import { BRIDGE_URL } from '../engine/bridge';
import { pairingStore } from '../engine/keyStore';
import type { FigurineSettings, StepName } from './engines';
import { STEP_NAMES } from './engines';

// The bridge's figurine jobs (docs/figurine-bridge.md): start one from a picture, ask how it is going, fetch the mesh,
// or stop it. Every path needs the pairing code. The page never trusts the mesh without its own print checks.

export type ViewLabel = 'left' | 'back' | 'right';
export const VIEW_LABELS: ViewLabel[] = ['left', 'back', 'right'];

// A picture as the bridge takes it: plain base64 of a JPEG or PNG.
export type BridgePicture = { base64: string; mimeType: 'image/jpeg' | 'image/png' };

export type StartRequest = {
  picture: BridgePicture;
  views: Partial<Record<ViewLabel, BridgePicture>>;
  settings: FigurineSettings;
  // false for a bridge that takes no settings with a job (its /health lists no engines)
  sendSettings: boolean;
};

export type JobState = 'running' | 'done' | 'failed' | 'cancelled';

export type JobStatus = {
  jobId: string;
  state: JobState;
  step: StepName | null;
  pct: number;
  steps: Record<StepName, number>;
  ms: number;
  bytes: number | null;
  error: { problem: string; message: string } | null;
};

export type BridgeProblem =
  | 'no-pairing'
  | 'bad-pairing'
  | 'no-bridge'
  | 'busy'
  | 'not-configured'
  | 'no-views'
  | 'bad-request'
  | 'no-job'
  | 'not-ready'
  | 'other';

export type Failure = { ok: false; problem: BridgeProblem; message: string };

export const FIGURINE_MESSAGES = {
  noPairing: 'Type the pairing code that the bridge shows in its terminal.',
  badPairing: 'The bridge did not accept this pairing code. Check the code in its terminal and try again.',
  noBridge: 'The GKod bridge is not answering on this Mac. Start it with bridge/.venv/bin/python -m gkod_bridge, then try again.',
  busy: 'The figurine engine is already making another figurine. Wait for it, or stop it.',
  notConfigured: 'No figurine engine is set up in the bridge on this Mac. Start it with FIGURINE_COMMAND set (see docs/figurine-bridge.md).',
  noJob: 'This figurine is not on the bridge any more. A finished one is kept for an hour, or until the next one starts.',
  notReady: 'The figurine is not finished yet.',
  badMesh: 'The bridge sent a file that is not an STL mesh, so it was not used.',
  other: 'Something went wrong while talking to the bridge. Try again.',
} as const;

type Deps = {
  fetch?: typeof fetch;
  getCode?: () => string | null;
  base?: string;
};

const text = (value: unknown) => (typeof value === 'string' ? value : undefined);

function isState(value: unknown): value is JobState {
  return value === 'running' || value === 'done' || value === 'failed' || value === 'cancelled';
}

/** The bridge's status answer, or null when it is not one. */
export function readStatus(data: unknown): JobStatus | null {
  if (!data || typeof data !== 'object') return null;
  const body = data as Record<string, unknown>;
  const jobId = text(body.job_id);
  if (!jobId || !isState(body.state)) return null;
  const steps = Object.fromEntries(STEP_NAMES.map((name) => [name, 0])) as Record<StepName, number>;
  if (Array.isArray(body.steps)) {
    for (const item of body.steps) {
      const step = item as { name?: unknown; pct?: unknown } | null;
      const name = step?.name;
      if (typeof name === 'string' && (STEP_NAMES as string[]).includes(name) && typeof step?.pct === 'number') {
        steps[name as StepName] = clampPct(step.pct);
      }
    }
  }
  const step = typeof body.step === 'string' && (STEP_NAMES as string[]).includes(body.step) ? (body.step as StepName) : null;
  const result = body.result as { bytes?: unknown } | null | undefined;
  const error = body.error as { problem?: unknown; message?: unknown } | null | undefined;
  return {
    jobId,
    state: body.state,
    step,
    pct: clampPct(typeof body.pct === 'number' ? body.pct : 0),
    steps,
    ms: typeof body.ms === 'number' && body.ms >= 0 ? body.ms : 0,
    bytes: typeof result?.bytes === 'number' ? result.bytes : null,
    error: error ? { problem: text(error.problem) ?? 'failed', message: text(error.message) ?? FIGURINE_MESSAGES.other } : null,
  };
}

function clampPct(value: number): number {
  return Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
}

/** What POST /figurine is sent. Settings go only to a bridge that takes them. */
export function startBody(req: StartRequest) {
  const views = VIEW_LABELS.filter((label) => req.views[label]).map((label) => ({ label, image: req.views[label]!.base64 }));
  return {
    image: req.picture.base64,
    format: 'stl',
    ...(views.length > 0 ? { views } : {}),
    ...(req.sendSettings
      ? { engine: req.settings.engine, mode: req.settings.mode, ink: req.settings.carve ? 'engrave' : 'off' }
      : {}),
  };
}

export function createFigurineClient({
  fetch: send = (input, init) => globalThis.fetch(input, init),
  getCode = () => pairingStore.get(),
  base = BRIDGE_URL,
}: Deps = {}) {
  type Call = { ok: true; response: Response } | Failure;

  async function call(path: string, init: RequestInit = {}): Promise<Call> {
    const pairing = getCode()?.trim();
    if (!pairing) return { ok: false, problem: 'no-pairing', message: FIGURINE_MESSAGES.noPairing };
    let response: Response;
    try {
      response = await send(`${base}${path}`, {
        ...init,
        cache: 'no-store',
        headers: { ...(init.body ? { 'content-type': 'application/json' } : {}), 'x-gkod-pairing': pairing },
      });
    } catch {
      if (init.signal?.aborted) return { ok: false, problem: 'other', message: 'Stopped.' };
      return { ok: false, problem: 'no-bridge', message: FIGURINE_MESSAGES.noBridge };
    }
    if (response.ok) return { ok: true, response };
    return { ok: false, ...(await problemOf(response)) };
  }

  return {
    async start(req: StartRequest): Promise<{ ok: true; jobId: string } | Failure> {
      const answer = await call('/figurine', { method: 'POST', body: JSON.stringify(startBody(req)) });
      if (!answer.ok) return answer;
      const data = (await answer.response.json().catch(() => null)) as { job_id?: unknown } | null;
      const jobId = text(data?.job_id);
      return jobId && /^[0-9a-f]{32}$/.test(jobId)
        ? { ok: true, jobId }
        : { ok: false, problem: 'other', message: FIGURINE_MESSAGES.other };
    },

    async status(jobId: string, signal?: AbortSignal): Promise<{ ok: true; status: JobStatus } | Failure> {
      const answer = await call(`/figurine/${jobId}`, { signal });
      if (!answer.ok) return answer;
      const status = readStatus(await answer.response.json().catch(() => null));
      return status ? { ok: true, status } : { ok: false, problem: 'other', message: FIGURINE_MESSAGES.other };
    },

    async result(jobId: string): Promise<{ ok: true; stl: ArrayBuffer } | Failure> {
      const answer = await call(`/figurine/${jobId}/result`);
      if (!answer.ok) return answer;
      try {
        const stl = await answer.response.arrayBuffer();
        return looksLikeBinaryStl(stl) ? { ok: true, stl } : { ok: false, problem: 'other', message: FIGURINE_MESSAGES.badMesh };
      } catch {
        return { ok: false, problem: 'no-bridge', message: FIGURINE_MESSAGES.noBridge };
      }
    },

    // true: stopped now; false: it had already ended
    async cancel(jobId: string): Promise<{ ok: true; cancelled: boolean } | Failure> {
      const answer = await call(`/figurine/${jobId}/cancel`, { method: 'POST' });
      if (!answer.ok) return answer;
      const data = (await answer.response.json().catch(() => null)) as { cancelled?: unknown } | null;
      return { ok: true, cancelled: data?.cancelled === true };
    },
  };
}

export type FigurineClient = ReturnType<typeof createFigurineClient>;

export const figurineClient = createFigurineClient();

/** A binary STL whose triangle count matches its size (the viewer and the checks read only binary STL). */
export function looksLikeBinaryStl(buf: ArrayBuffer): boolean {
  if (buf.byteLength < 84) return false;
  const count = new DataView(buf).getUint32(80, true);
  return count > 0 && 84 + 50 * count === buf.byteLength;
}

async function problemOf(response: Response): Promise<{ problem: BridgeProblem; message: string }> {
  const data = (await response.json().catch(() => null)) as { error?: unknown; message?: unknown } | null;
  const said = text(data?.message);
  const code = text(data?.error);
  if (response.status === 401) return { problem: 'bad-pairing', message: FIGURINE_MESSAGES.badPairing };
  if (response.status === 404) return { problem: 'no-job', message: FIGURINE_MESSAGES.noJob };
  if (response.status === 409) {
    return code === 'not-ready'
      ? { problem: 'not-ready', message: said ?? FIGURINE_MESSAGES.notReady }
      : { problem: 'busy', message: FIGURINE_MESSAGES.busy };
  }
  if (response.status === 503) {
    return code === 'no-views'
      ? { problem: 'no-views', message: said ?? FIGURINE_MESSAGES.other }
      : { problem: 'not-configured', message: said ?? FIGURINE_MESSAGES.notConfigured };
  }
  if (response.status === 400 || response.status === 413) return { problem: 'bad-request', message: said ?? FIGURINE_MESSAGES.other };
  return { problem: 'other', message: said ?? FIGURINE_MESSAGES.other };
}
