import { type FormEvent, useRef, useState } from 'react';
import { ComparePanel } from '../compare/ComparePanel';
import { SIDES, type Side } from '../compare/run';
import { cantRun, inBrowser, MODEL_BYTES, useComparison } from '../compare/useComparison';
import { baseModelStatus, BROWSER_MODEL, type BrowserModelState, browserModelStatus, engineSettings, sizeText, useBrowserModel } from '../engine';
import { makerHandoff } from '../engine-ui/handoff';
import { chips } from '../engine-ui/rules';
import { makeMode } from '../figurine/store';
import { links } from '../router';
import { sameSection } from '../shell/Header';

// "Try it live": the visitor's own request to both models in this browser, compared the way the saved answers are
// (the same run, compile and checks as the #/compare screen), or to our model alone in the maker.

const HF_TRAINED = 'https://huggingface.co/shriyamgera/gkod-1.5b-browser-int8';
const HF_BASE = 'https://huggingface.co/shriyamgera/qwen2.5-coder-1.5b-instruct-browser-int8';

type Choice = 'compare' | 'mine';

export function TryLive() {
  const states: Record<Side, BrowserModelState> = { base: useBrowserModel(baseModelStatus), trained: useBrowserModel(browserModelStatus) };
  const canRun = !cantRun(states.base) && !cantRun(states.trained);
  const [request, setRequest] = useState('');
  const [choice, setChoice] = useState<Choice>('compare');
  const [note, setNote] = useState('');
  const comparison = useComparison();
  const { steps, shown, running } = comparison;
  const box = useRef<HTMLTextAreaElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  const toDownload = SIDES.filter((side) => !inBrowser(states[side]));
  const downloadBytes = toDownload.reduce((sum, side) => sum + MODEL_BYTES[side], 0);
  const mineHere = inBrowser(states.trained);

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

  const mainLabel = running ? 'Comparing' : choice === 'mine' ? 'Open the maker' : 'Compare live';

  return (
    <>
      <div className="home-try">
        <div>
          {canRun ? (
            <form onSubmit={submit} noValidate>
              <div className="home-box">
                <label htmlFor="try-request" className="visually-hidden">
                  Your request for both models
                </label>
                <textarea
                  id="try-request"
                  ref={box}
                  value={request}
                  onChange={(e) => setRequest(e.target.value)}
                  onKeyDown={onKey}
                  placeholder="e.g. a phone stand for a 9 mm thick phone, tilted back a little, with a slot for the cable"
                  maxLength={500}
                  rows={3}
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
                <legend className="visually-hidden">Which models to download</legend>
                <label className={choice === 'compare' ? 'home-opt home-opt-on' : 'home-opt'}>
                  <input type="radio" name="try-choice" checked={choice === 'compare'} onChange={() => setChoice('compare')} />
                  <span>
                    <strong>Compare with the untrained model</strong>
                    <small>
                      {toDownload.length === 0
                        ? 'Both models are in this browser already, so they start in seconds.'
                        : toDownload.length === 2
                          ? `Both models, a one-time download of about ${sizeText(downloadBytes)}. Your browser keeps them for next time.`
                          : `One model left to download, about ${sizeText(downloadBytes)}. Your browser keeps it for next time.`}
                    </small>
                  </span>
                </label>
                <label className={choice === 'mine' ? 'home-opt home-opt-on' : 'home-opt'}>
                  <input type="radio" name="try-choice" checked={choice === 'mine'} onChange={() => setChoice('mine')} />
                  <span>
                    <strong>Only my fine-tuned model</strong>
                    <small>
                      {mineHere ? 'It is in this browser already.' : `About ${sizeText(BROWSER_MODEL.bytes)}, once.`} Opens the full maker
                      with sizes, checks and the slicer.
                    </small>
                  </span>
                </label>
              </fieldset>
            </form>
          ) : (
            <div className="home-cant">
              <p>
                <strong>{cantRunReason(states)}</strong>
              </p>
              <p>
                The six saved answers above need nothing. The before and after screen compiles and checks them in your
                browser. <a href={links.compare}>Open it</a>
              </p>
            </div>
          )}
        </div>

        <div className="home-facts">
          <div className="home-fact">
            <strong>Runs on your computer</strong>
            Nothing you type leaves it. No account, no server, no key.
          </div>
          <div className="home-fact">
            <strong>Needs WebGPU</strong>
            A recent Chrome, Edge or Safari. A laptop is enough: the two models run one after the other, never both at once.
          </div>
          <div className="home-fact">
            <strong>Same models as the numbers</strong>
            8-bit ONNX copies on Hugging Face:{' '}
            <a href={HF_TRAINED} target="_blank" rel="noreferrer">
              fine-tuned<span className="visually-hidden"> (opens in a new tab)</span>
            </a>{' '}
            and{' '}
            <a href={HF_BASE} target="_blank" rel="noreferrer">
              untrained<span className="visually-hidden"> (opens in a new tab)</span>
            </a>
            .
          </div>
          <div className="home-fact">
            <strong>Not ready to download?</strong>
            The six saved answers above need nothing.{' '}
            <a href={links.section('results')} onClick={(event) => sameSection(event, 'results')}>
              See them again
            </a>
          </div>
        </div>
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

function cantRunReason(states: Record<Side, BrowserModelState>): string {
  if (states.base.status === 'unsupported' || states.trained.status === 'unsupported') {
    return 'This browser has no WebGPU, so the two models cannot run here.';
  }
  return 'The two models are not set up on this copy of the site.';
}
