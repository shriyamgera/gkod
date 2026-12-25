import { type FormEvent, useRef, useState } from 'react';
import { ComparePanel } from '../compare/ComparePanel';
import { SIDES, type Side } from '../compare/run';
import { cantRun, inBrowser, MODEL_BYTES, useComparison } from '../compare/useComparison';
import { baseModelStatus, type BrowserModelState, browserModelStatus, engineSettings, sizeText, useBrowserModel } from '../engine';
import { makerHandoff } from '../engine-ui/handoff';
import { chips } from '../engine-ui/rules';
import { makeMode } from '../figurine/store';
import { links } from '../router';
import { goToExamples } from '../shell/Header';

// "Try it yourself": the visitor's own request, to the GKod model alone (in the maker) or to it and the untrained
// model side by side here, with the same run, compile and checks as the #/compare screen.

type Choice = 'mine' | 'compare';

export function TryLive() {
  const states: Record<Side, BrowserModelState> = { base: useBrowserModel(baseModelStatus), trained: useBrowserModel(browserModelStatus) };
  const canRun = !cantRun(states.base) && !cantRun(states.trained);
  const [request, setRequest] = useState('');
  const [choice, setChoice] = useState<Choice>('mine');
  const [note, setNote] = useState('');
  const comparison = useComparison();
  const { steps, shown, running } = comparison;
  const box = useRef<HTMLTextAreaElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  const toDownload = SIDES.filter((side) => !inBrowser(states[side]));
  const downloadBytes = toDownload.reduce((sum, side) => sum + MODEL_BYTES[side], 0);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (running) return;
    const text = request.trim();
    if (choice === 'mine') {
      // the maker, with our model in this browser; it makes the words at once, and asks before it downloads
      engineSettings.setEngine('browser');
      makeMode.set('part');
      if (text) makerHandoff.set(text);
      window.location.hash = links.make;
      return;
    }
    if (!text) {
      setNote('Type a part to print, or pick one below.');
      box.current?.focus();
      return;
    }
    setNote('');
    await comparison.run(text);
  }

  function stop() {
    // the Stop button is about to go, so focus moves back to the main button first
    button.current?.focus();
    comparison.stop();
  }

  function pick(chip: string) {
    setRequest(chip);
    setNote('');
    const field = box.current;
    if (!field) return;
    field.focus();
    requestAnimationFrame(() => field.setSelectionRange(chip.length, chip.length));
  }

  function onKey(event: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  }

  const mainLabel = running ? 'Comparing' : choice === 'mine' ? 'Make it' : 'Compare';

  return (
    <>
      <div className="home-try">
        {canRun ? (
          <form onSubmit={submit} noValidate>
            <div className="home-box">
              <label htmlFor="try-request" className="visually-hidden">
                Your part
              </label>
              <textarea
                id="try-request"
                ref={box}
                value={request}
                onChange={(e) => setRequest(e.target.value)}
                onKeyDown={onKey}
                placeholder="e.g. a phone stand for a 9 mm thick phone"
                maxLength={500}
                rows={2}
              />
              <div className="home-box-foot">
                <div className="chips" role="group" aria-labelledby="try-chips">
                  <span className="muted" id="try-chips">
                    Or try
                  </span>
                  {chips.map((chip) => (
                    <button key={chip} type="button" className="chip" onClick={() => pick(chip)}>
                      {chip}
                    </button>
                  ))}
                </div>
                <div className="home-box-actions">
                  {running && (
                    <button type="button" className="eu-quiet" onClick={stop}>
                      Stop
                    </button>
                  )}
                  <button ref={button} type="submit" className="home-btn home-btn-primary" aria-disabled={running ? true : undefined}>
                    {mainLabel}
                    {!running && <span aria-hidden="true">→</span>}
                  </button>
                </div>
              </div>
            </div>
            {note && (
              <p role="alert" className="home-try-note">
                {note}
              </p>
            )}
            <fieldset className="home-choice" disabled={running}>
              <legend className="visually-hidden">Model</legend>
              <label>
                <input type="radio" name="try-choice" checked={choice === 'mine'} onChange={() => setChoice('mine')} />
                <span>
                  GKod model <span className="muted">{downloadNote(inBrowser(states.trained) ? 0 : MODEL_BYTES.trained)}</span>
                </span>
              </label>
              <label>
                <input type="radio" name="try-choice" checked={choice === 'compare'} onChange={() => setChoice('compare')} />
                <span>
                  Compare with the untrained model <span className="muted">{downloadNote(downloadBytes)}</span>
                </span>
              </label>
            </fieldset>
          </form>
        ) : (
          <p className="home-cant">
            {cantRunReason(states)} <a href={links.compare}>See the saved answers</a>
          </p>
        )}
        <p className="home-try-foot muted">
          {canRun && 'Runs in your browser, so nothing you type leaves your computer. '}No download:{' '}
          <a href={links.make} onClick={goToExamples}>
            open an example
          </a>
        </p>
      </div>

      {shown && (
        <div className="home-live">
          <p className="compare-asked">
            <span className="muted">Request: </span>“{shown}”
          </p>
          <div className="compare-panels">
            {SIDES.map((side) => (
              <ComparePanel key={side} side={side} step={steps[side]} request={shown} saved={false} heading="h3" />
            ))}
          </div>
        </div>
      )}
    </>
  );
}

const downloadNote = (bytes: number) => (bytes === 0 ? 'already downloaded' : `${sizeText(bytes)} download, once`);

function cantRunReason(states: Record<Side, BrowserModelState>): string {
  if (states.base.status === 'unsupported' || states.trained.status === 'unsupported') {
    return 'The models need WebGPU, in a recent Chrome, Edge or Safari.';
  }
  return 'The models are not set up on this copy of the site.';
}
