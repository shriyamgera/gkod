import type { BridgeHealth } from '../engine';
import { type Failure, type FigurineClient, VIEW_LABELS, type ViewLabel } from './api';
import { offeredEngines, takesViews } from './engines';
import { thumbnail } from './picture';
import { type Draft, jobMemory, type SavedJob, titleFrom } from './store';

export const PICTURE_FIRST = 'Add a picture first.';

// Pictures shown on the job's screens in this tab; a reload falls back to the small copy kept with the job.
export const jobPictures = new Map<string, string>();

/** The extra views a job sends: only for an engine on this bridge that reads them. */
export function viewsToSend(draft: Draft, health: BridgeHealth): ViewLabel[] {
  const engines = health.figurine.engines;
  const reads = engines ? takesViews(draft.settings.engine, engines) : health.figurine.views;
  return reads ? VIEW_LABELS.filter((label) => draft.views[label]) : [];
}

/** Starts the figurine on the bridge and remembers it on this device. */
export async function startJob(
  client: FigurineClient,
  draft: Draft,
  health: BridgeHealth,
): Promise<{ ok: true; jobId: string } | Failure> {
  const picture = draft.picture;
  if (!picture) return { ok: false, problem: 'bad-request', message: PICTURE_FIRST };
  const engines = health.figurine.engines;
  // an engine this bridge does not offer is never asked for
  const offered = offeredEngines(engines);
  const settings = offered.includes(draft.settings.engine) ? draft.settings : { ...draft.settings, engine: offered[0]! };
  const views = viewsToSend({ ...draft, settings }, health);
  const started = await client.start({
    picture,
    views: Object.fromEntries(views.map((label) => [label, draft.views[label]!])),
    settings,
    sendSettings: engines !== null,
  });
  if (!started.ok) return started;
  jobPictures.set(started.jobId, picture.url);
  const saved: SavedJob = {
    jobId: started.jobId,
    title: titleFrom(draft.prompt),
    fromPicture: !draft.prompt.trim(),
    pictureName: picture.name,
    thumb: await thumbnail(picture.url),
    settings,
    views,
    startedAt: Date.now(),
    marks: {},
  };
  jobMemory.save(saved);
  return started;
}
