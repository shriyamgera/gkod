import { Disclosure } from '../part/Disclosure';
import { links } from '../router';
import { FIGURINE_ENGINES, modelName } from './engines';
import { formatDuration } from './progress';
import { jobPictures } from './startJob';
import type { SavedJob } from './store';

// What every finished figurine shows: the picture it came from, and how it was made.

type Made = { saved: SavedJob; known: boolean };

/** "Made from this picture": the picture, the engine, the time. */
export function MadeFrom({ saved, known, tookMs }: Made & { tookMs: number }) {
  const picture = jobPictures.get(saved.jobId) ?? saved.thumb;
  const views = saved.views.length;
  const model = modelName(saved.settings.engine, views);
  return (
    <div className="made-from">
      {picture && <img src={picture} alt="" />}
      <p>
        <strong>{picture ? 'Made from this picture' : 'Made from your picture'}</strong>
        <br />
        <span className="muted">
          {known ? (
            <>
              {saved.fromPicture || !saved.pictureName ? 'Your picture' : `Your picture (${saved.pictureName})`}
              {views > 0 ? ` and ${views} extra view${views > 1 ? 's' : ''}` : ''}, then {model} on the owner's Mac in{' '}
              {formatDuration(tookMs / 1000)}
            </>
          ) : (
            `On the owner's Mac in ${formatDuration(tookMs / 1000)}. It was started in another browser, so how it was made is not known here.`
          )}
        </span>
      </p>
      <a className="eu-quiet" href={links.figurine}>
        Try another picture
      </a>
    </div>
  );
}

/** "How this was made": the open models and their licences, and GKod's own steps. */
export function HowMade({ saved, known, parts = false }: Made & { parts?: boolean }) {
  const engine = FIGURINE_ENGINES[saved.settings.engine];
  const model = modelName(saved.settings.engine, saved.views.length);
  const own = parts
    ? 'the cuts, the pegs and sockets, the plate'
    : known
      ? saved.settings.mode === 'flat'
        ? 'the pose'
        : 'plinth'
      : '';
  const carved = known && saved.settings.carve ? ', the carved lines' : '';
  return (
    <Disclosure title="How this was made" defaultOpen>
      <ul className="notes">
        <li>
          <b>Made by open models, not by GKod's own model.</b> Picture: your own. Cut-out: rembg with U2-Net (MIT,
          Apache-2.0). 3D shape:{' '}
          {!known
            ? "the engine on the owner's Mac: TRELLIS.2 by Microsoft (MIT), or Hunyuan3D-2 by Tencent for the owner's own prints"
            : saved.settings.engine === 'trellis'
              ? "TRELLIS.2 by Microsoft (MIT), with Meta's DINOv3 image model (its licence bans military use)"
              : `${model} by Tencent, for the owner's own prints only`}
          . Clean-up{own ? `, ${own}` : ''}
          {carved} and checks: GKod's own code.
        </li>
        <li>
          <b>Runs on the owner's Mac.</b> The 3D step needs it switched on, so figurines are sometimes not available.
          Parts never need it.
        </li>
        <li>
          {!known ? (
            <>
              <b>Licence.</b> It depends on the engine that made it: see the <a href={links.notices}>notices</a>. Your
              pictures and figurines are never used to train GKod's models.
            </>
          ) : engine.ownerOnly ? (
            <>
              <b>Licence.</b> Hunyuan's licence covers the owner's own prints only, so this choice never appears on the
              public site. Its figurines never train any model.
            </>
          ) : (
            <>
              <b>Licence.</b> The file is free for you to print and share. If the picture shows someone else's character,
              their rights still apply. Your pictures and figurines are never used to train GKod's models.
            </>
          )}
        </li>
      </ul>
    </Disclosure>
  );
}

export function slug(text: string): string {
  return text
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .slice(0, 40)
    .replace(/^_+|_+$/g, '');
}
