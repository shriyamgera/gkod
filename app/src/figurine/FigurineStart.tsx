import { useRef, useState } from 'react';
import { bridgeStatus } from '../engine';
import { PromptBox } from '../engine-ui/PromptBox';
import { links } from '../router';
import { aboutMinutes, totalSeconds } from './engines';
import { localEngine, LocalEngineNote, useFigurineBridge } from './LocalEngine';
import { FigurinePhotoButton } from './PicturePicker';
import { figurineDraft, jobMemory, useDraft } from './store';
import './figurine.css';

export const FIGURINE_PLACEHOLDER = 'e.g. a round clay bird riding a wooden sled';
export const NEEDS_PICTURE = 'Add a picture of it too. A figurine is made from a picture; making the picture from your words alone is coming.';

/** The start screen in figurine mode: words to name it, the picture it is made from, and whether the engine is on. */
export function FigurineStart() {
  const draft = useDraft();
  const bridge = useFigurineBridge();
  const [note, setNote] = useState('');
  const textarea = useRef<HTMLTextAreaElement>(null);
  const makeButton = useRef<HTMLButtonElement>(null);
  const engine = localEngine(bridge, bridgeStatus.mayOffer());
  const latest = jobMemory.latest();
  const minutes = aboutMinutes(totalSeconds(draft.settings, 0));

  async function make() {
    if (!draft.picture) {
      setNote(draft.prompt.trim() ? NEEDS_PICTURE : 'Add a picture of what you want to print, and a few words to name it.');
      makeButton.current?.focus();
      return;
    }
    let state = bridgeStatus.snapshot();
    // the owner, on the public site, may not have looked for the bridge yet
    if (state.status !== 'found' && bridgeStatus.mayOffer() && state.status !== 'checking') state = await bridgeStatus.check();
    if (state.status !== 'found' || !state.health.figurine.ready) {
      setNote('Figurines need the local engine on the owner’s Mac, so they cannot be made from this page.');
      return;
    }
    setNote('');
    window.location.hash = links.figurine;
  }

  return (
    <>
      <div className="start-make">
        {engine.kind !== 'ready' && <LocalEngineNote engine={engine} settings={draft.settings} />}
        <div className={engine.kind !== 'ready' ? 'fig-after-box' : undefined}>
          <PromptBox
            value={draft.prompt}
            onChange={(prompt) => figurineDraft.update({ prompt })}
            busy={false}
            onSubmit={() => void make()}
            textareaRef={textarea}
            buttonRef={makeButton}
            label="Describe the figurine you want to print"
            placeholder={FIGURINE_PLACEHOLDER}
            keysHint="Enter goes on to the picture and its settings. Shift and Enter adds a new line."
            photo={<FigurinePhotoButton picture={draft.picture} onChange={(picture) => figurineDraft.update({ picture })} />}
          />
        </div>
        <div className={note ? 'make-status has-text' : 'make-status'}>
          <p role="status">{note}</p>
        </div>
        {engine.kind === 'ready' && <LocalEngineNote engine={engine} settings={draft.settings} />}
        {latest && (
          <p className="fig-latest">
            {latest.ended === 'done' ? 'Your last figurine is ready: ' : 'A figurine is being made: '}
            <a href={links.figurineJob(latest.jobId)}>{latest.title}</a>
          </p>
        )}
      </div>

      <ol className="steps" aria-label="How a figurine is made">
        <li>
          <span className="mono muted">1</span>
          <strong>Add a picture</strong>
          <span className="step-text">A drawing or a photo of one character. Your words name it.</span>
        </li>
        <li>
          <span className="mono muted">2</span>
          <strong>Watch it take shape</strong>
          <span className="step-text">Five steps on the owner's Mac, {minutes} in all.</span>
        </li>
        <li>
          <span className="mono muted">3</span>
          <strong>Print it</strong>
          <span className="step-text">It comes upright on an oval plinth, checked for printing, ready for the slicer.</span>
        </li>
      </ol>
    </>
  );
}
