import { useEffect, useId, useRef, useState } from 'react';
import { bridgeStatus, forgetTurnedDown, pairingStore, useBridgeStatus } from '../engine';
import { PairingPanel } from '../engine-ui/PairingPanel';
import { WarningIcon } from '../part/LiveStatus';
import { SizeControl } from '../part/SizeControl';
import '../part/part.css';
import '../print-ui/print-ui.css';
import { links } from '../router';
import { type Failure, figurineClient, VIEW_LABELS, type ViewLabel } from './api';
import {
  aboutMinutes,
  chosenEngine,
  FIGURINE_ENGINES,
  type FigurineEngineId,
  modelName,
  offeredEngines,
  type StandMode,
  takesViews,
  totalSeconds,
} from './engines';
import { localEngine, LocalEngineBox } from './LocalEngine';
import { MAX_HEIGHT, MIN_HEIGHT } from './mesh';
import type { FigurinePicture } from './picture';
import { CameraIcon, usePicturePicker } from './PicturePicker';
import { startJob } from './startJob';
import { figurineDraft, makeMode, titleFrom, useDraft } from './store';
import './figurine.css';

const VIEW_NAMES: Record<ViewLabel, string> = { left: 'Left side', back: 'Back', right: 'Right side' };

/** Step 1 of 2: the picture, any extra views, and how to make it. */
export function PictureScreen() {
  const draft = useDraft();
  const bridge = useBridgeStatus();
  const engine = localEngine(bridge, bridgeStatus.mayOffer());
  const health = bridge.status === 'found' ? bridge.health : null;
  const engines = health?.figurine.engines ?? null;
  const offered = offeredEngines(engines);
  const settings = { ...draft.settings, engine: chosenEngine(draft.picked ? draft.settings.engine : null, engines) };
  const readsViews = engines ? takesViews(settings.engine, engines) : Boolean(health?.figurine.views);
  const views = readsViews ? VIEW_LABELS.filter((label) => draft.views[label]).length : 0;
  const [starting, setStarting] = useState(false);
  const [note, setNote] = useState('');
  const [failure, setFailure] = useState<Failure | null>(null);
  const [askCode, setAskCode] = useState<string | null>(null);
  const goButton = useRef<HTMLButtonElement>(null);
  const picker = usePicturePicker((picture) => figurineDraft.update({ picture }));
  const id = useId();

  // on this computer's own pages, or once found before, the bridge is looked for at once
  useEffect(() => {
    if (bridgeStatus.mayLookOnItsOwn() && bridgeStatus.snapshot().status === 'unknown') void bridgeStatus.check();
  }, []);

  const title = titleFrom(draft.prompt);
  const total = totalSeconds(settings, views);
  const model = modelName(settings.engine, views);

  async function go() {
    if (starting) return;
    setNote('');
    setFailure(null);
    if (!draft.picture) {
      setNote('Add a picture first.');
      return;
    }
    let state = bridgeStatus.snapshot();
    if (state.status !== 'found' && bridgeStatus.mayOffer() && state.status !== 'checking') state = await bridgeStatus.check();
    if (state.status !== 'found' || !state.health.figurine.ready) {
      setNote('Figurines need the local engine on the owner’s Mac, so the 3D step cannot start from this page.');
      return;
    }
    if (!pairingStore.get()) {
      setAskCode('');
      return;
    }
    setStarting(true);
    const started = await startJob(figurineClient, { ...draft, settings, picked: true }, state.health);
    setStarting(false);
    if (started.ok) {
      window.location.hash = links.figurineJob(started.jobId);
      return;
    }
    if (started.problem === 'no-pairing' || started.problem === 'bad-pairing') {
      forgetTurnedDown('bad-pairing');
      setAskCode(started.problem === 'bad-pairing' ? started.message : '');
      return;
    }
    if (started.problem === 'no-bridge') void bridgeStatus.check();
    setFailure(started);
  }

  function setEngine(next: FigurineEngineId) {
    figurineDraft.update({ settings: { ...settings, engine: next }, picked: true });
  }

  function setMode(next: StandMode) {
    figurineDraft.update({ settings: { ...settings, mode: next } });
  }

  return (
    <div className="part">
      <div className="part-head">
        <div className="part-heading">
          <a className="back-link" href={links.start} onClick={() => makeMode.set('figurine')}>
            ← Change the words
          </a>
          <div className="part-title">
            <h1 className="display" tabIndex={-1}>
              {title}
            </h1>
            <span className="mono muted">Step 1 of 2: picture and settings</span>
          </div>
        </div>
      </div>

      <div className="part-columns">
        <section className="part-view" aria-label="Pictures">
          {picker.field}
          <div className="pic-frame">
            {draft.picture ? (
              <img src={draft.picture.url} alt="Your picture" />
            ) : (
              <div className="pic-empty">
                <p>No picture yet.</p>
                <button type="button" className="eu-quiet" onClick={picker.open} aria-disabled={picker.reading ? true : undefined}>
                  <CameraIcon />
                  {picker.reading ? 'Reading the picture…' : 'Add a picture'}
                </button>
              </div>
            )}
          </div>
          <div className="viewer-summary">
            <span>{draft.picture ? `Your picture: ${draft.picture.name}` : 'No picture'}</span>
            {draft.picture && (
              <span className="mono muted">
                {draft.picture.width} × {draft.picture.height}
              </span>
            )}
          </div>
          <ExtraViews views={draft.views} on={readsViews} engineName={FIGURINE_ENGINES[settings.engine].short} />
        </section>

        <aside className="part-side side-block" aria-label="Picture and settings">
          <h2>Is this the look you want?</h2>
          <p className="prompt-said">
            {draft.prompt.trim() ? `“${draft.prompt.trim()}”` : 'From your picture. The background is cut away in the next step.'}
          </p>
          <p>
            The 3D step copies this picture: the pose, the outline and every bit you can see. What is hidden behind it is
            guessed.
          </p>

          <section className="print fig-settings" aria-labelledby={`${id}-set`}>
            <h2 id={`${id}-set`}>How to make it</h2>

            <fieldset className="print-field">
              <legend>3D engine</legend>
              <div className="print-choices one">
                {offered.map((choice) => (
                  <label key={choice} className="print-choice">
                    <input
                      type="radio"
                      name={`${id}-engine`}
                      value={choice}
                      checked={settings.engine === choice}
                      onChange={() => setEngine(choice)}
                    />
                    <span>
                      <span className="choice-title">{FIGURINE_ENGINES[choice].label}</span>
                      <span className="print-help">{FIGURINE_ENGINES[choice].help}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>

            <fieldset className="print-field">
              <legend>How it stands</legend>
              <div className="print-choices one">
                <label className="print-choice">
                  <input type="radio" name={`${id}-stand`} value="plinth" checked={settings.mode === 'plinth'} onChange={() => setMode('plinth')} />
                  <span>
                    Upright on an oval plinth
                    <span className="print-help">As in the picture, on a 3 mm base</span>
                  </span>
                </label>
                <label className="print-choice">
                  <input type="radio" name={`${id}-stand`} value="flat" checked={settings.mode === 'flat'} onChange={() => setMode('flat')} />
                  <span>
                    Laid flat
                    <span className="print-help">Fewer supports; it may lie on its head</span>
                  </span>
                </label>
                <label className="print-choice">
                  <input
                    type="radio"
                    name={`${id}-stand`}
                    value="parts"
                    checked={settings.mode === 'parts'}
                    // a bridge that takes no settings would make it whole, not in pieces
                    disabled={Boolean(health) && !engines}
                    onChange={() => setMode('parts')}
                  />
                  <span>
                    Split into parts
                    <span className="print-help">
                      Pieces that print with no supports, joined by pegs. Adds 6 to 13 minutes.
                    </span>
                  </span>
                </label>
              </div>
            </fieldset>

            {settings.mode === 'parts' && (
              <div className="print-field fig-height">
                <SizeControl
                  param={{ name: 'height', value: settings.height, min: MIN_HEIGHT, max: MAX_HEIGHT, step: 1, caption: 'When put together (mm)' }}
                  value={settings.height}
                  onChange={(height) => figurineDraft.update({ settings: { ...settings, height } })}
                />
                <p className="print-help">
                  Chosen now: the pegs and sockets fit to 0.2 mm, so the pieces cannot be scaled once they are made.
                </p>
              </div>
            )}

            <label className="print-choice">
              <input
                type="checkbox"
                checked={settings.carve}
                onChange={(event) => figurineDraft.update({ settings: { ...settings, carve: event.target.checked } })}
              />
              <span>
                <span className="choice-title">
                  Carve painted lines (eyes, mouth) <span className="tag">Experimental</span>
                </span>
                <span className="print-help">
                  Thin grooves, 0.4 mm deep, where the picture paints lines, so a one-colour print still shows them. Adds 1
                  to 2 minutes.
                </span>
              </span>
            </label>

            {health && !engines && (
              <p className="print-help">This bridge takes no settings with a job: it makes the figurine its own way.</p>
            )}

            <div className="eta">
              <strong>{capital(aboutMinutes(total))}</strong>
              <span className="muted">
                on the owner's Mac, with {model}
                {settings.carve ? ', lines carved' : ''}
                {settings.mode === 'parts' ? `, in pieces ${settings.height} mm tall` : ''}
              </span>
            </div>
          </section>

          {engine.kind !== 'ready' && <LocalEngineBox engine={engine} />}

          <div className="pic-actions">
            <button
              ref={goButton}
              type="button"
              className="eu-main"
              aria-disabled={starting || engine.kind !== 'ready' || !draft.picture ? true : undefined}
              onClick={() => void go()}
            >
              {starting ? 'Starting…' : 'Make the figurine'}
              {!starting && (
                <svg width="20" height="14" viewBox="0 0 20 14" aria-hidden="true">
                  <path d="M0 7h18M12 1l6 6-6 6" fill="none" stroke="currentColor" strokeWidth="2.2" />
                </svg>
              )}
            </button>
            <button type="button" className="eu-quiet" onClick={picker.open} aria-disabled={picker.reading ? true : undefined}>
              {draft.picture ? 'Use another picture' : 'Use my own picture'}
            </button>
          </div>
          {picker.error && <p className="photo-error">{picker.error}</p>}
          <p className="make-status has-text" role="status">
            {note || picker.said}
          </p>

          {askCode !== null && (
            <section className="key-inline" aria-label="Pairing code">
              <PairingPanel
                title="Pair with the bridge on this Mac"
                message={askCode || undefined}
                autoFocus
                onCodeSet={() => {
                  setAskCode(null);
                  void go();
                }}
                onCancel={() => {
                  setAskCode(null);
                  goButton.current?.focus();
                }}
              />
            </section>
          )}

          {failure && (
            <div className="make-problem" role="alert">
              <h2>
                <WarningIcon />
                {failure.problem === 'busy' ? 'The figurine engine is busy' : 'Could not start the figurine'}
              </h2>
              <p>{failure.message}</p>
            </div>
          )}

          <div>
            <p className="tips-title">Pictures that work best</p>
            <ul className="tips muted">
              <li>One character, whole body in view</li>
              <li>Plain background, no text</li>
              <li>Seen from the front or a little to one side</li>
              <li>Thick legs and tails print better than thin ones</li>
            </ul>
          </div>
        </aside>
      </div>
    </div>
  );
}

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Up to three real views of the same thing from other sides, for an engine that reads them. */
function ExtraViews({ views, on, engineName }: { views: Partial<Record<ViewLabel, FigurinePicture>>; on: boolean; engineName: string }) {
  const titleId = useId();
  const whyId = useId();
  const count = VIEW_LABELS.filter((label) => views[label]).length;
  return (
    <div className="views" role="group" aria-labelledby={titleId} aria-describedby={whyId}>
      <div className="views-head">
        <h2 id={titleId}>Extra views</h2>
        <span className="muted">optional</span>
      </div>
      <p className="views-why" id={whyId}>
        Real side and back views make a much better shape.
      </p>
      <div className="slots">
        {VIEW_LABELS.map((label) => (
          <ViewSlot key={label} label={label} picture={on ? (views[label] ?? null) : null} on={on} />
        ))}
      </div>
      <p className="views-note" aria-live="polite">
        {!on ? (
          <>
            <span className="tag">Coming</span>
            <span>The free engine reads the main picture only, for now.</span>
          </>
        ) : count > 0 ? (
          <span>
            {count} of 3 added. {engineName} uses them for the sides and the back.
          </span>
        ) : (
          <span>Real photos or drawings of the same thing only. Made-up views gave worse shapes in our tests.</span>
        )}
      </p>
    </div>
  );
}

function ViewSlot({ label, picture, on }: { label: ViewLabel; picture: FigurinePicture | null; on: boolean }) {
  const name = VIEW_NAMES[label];
  const picker = usePicturePicker((chosen) => figurineDraft.update({ views: { ...figurineDraft.get().views, [label]: chosen } }));
  const addButton = useRef<HTMLButtonElement>(null);

  if (picture) {
    return (
      <div className="slot slot-full">
        <span className="slot-pic">
          <img src={picture.url} alt="" />
        </span>
        <span>{name}</span>
        <button
          type="button"
          className="slot-x"
          aria-label={`Remove the ${name.toLowerCase()} view`}
          onClick={() => {
            const rest = { ...figurineDraft.get().views };
            delete rest[label];
            figurineDraft.update({ views: rest });
          }}
        >
          ×
        </button>
      </div>
    );
  }
  return (
    <>
      {picker.field}
      <button
        ref={addButton}
        type="button"
        className="slot"
        aria-disabled={!on || picker.reading ? true : undefined}
        aria-label={`Add a ${name.toLowerCase()} view`}
        title={picker.error ?? undefined}
        onClick={on && !picker.reading ? picker.open : undefined}
      >
        <span className="slot-plus" aria-hidden="true">
          +
        </span>
        <span>{picker.reading ? 'Reading…' : picker.error ? `${name}: could not read it` : name}</span>
      </button>
    </>
  );
}
