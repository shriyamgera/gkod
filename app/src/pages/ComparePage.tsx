import { type FormEvent, useEffect, useRef, useState } from 'react';
import { ComparePanel, DownloadNote } from '../compare/ComparePanel';
import { type Side, SIDES } from '../compare/run';
import { chipLabel, type SavedComparison, savedComparisons, suggestedRequests } from '../compare/saved';
import { cantRun, inBrowser, MODEL_BYTES, useComparison } from '../compare/useComparison';
import { baseModelStatus, type BrowserModelState, browserModelStatus, sizeText, useBrowserModel } from '../engine';

// Before vs after training: one request to the untrained model and to ours, both in this browser, side by side.
// Where they cannot run here, saved answers from our test run stand in, compiled and checked here all the same.
// The home page's "Try it live" runs the same comparison; this screen keeps the saved answers for any browser.

const TRAINING_README = 'https://github.com/shriyamgera/gkod#the-fine-tuned-model';

type Mode = 'live' | 'saved';

export function ComparePage() {
  const states: Record<Side, BrowserModelState> = { base: useBrowserModel(baseModelStatus), trained: useBrowserModel(browserModelStatus) };
  const canRun = !cantRun(states.base) && !cantRun(states.trained);
  const [mode, setMode] = useState<Mode>(() => (cantRun(baseModelStatus.snapshot()) || cantRun(browserModelStatus.snapshot()) ? 'saved' : 'live'));
  const [request, setRequest] = useState('');
  const [savedId, setSavedId] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const comparison = useComparison();
  const { steps, shown, running } = comparison;
  const input = useRef<HTMLInputElement>(null);
  const compareButton = useRef<HTMLButtonElement>(null);

  function showSaved(row: SavedComparison) {
    setSavedId(row.id);
    comparison.showSaved(row);
  }

  // the saved screen opens on its first request, so there is something to see at once
  useEffect(() => {
    if (mode === 'saved' && savedId === null && savedComparisons[0]) showSaved(savedComparisons[0]);
  }, [mode]);

  async function compare(event: FormEvent) {
    event.preventDefault();
    if (running) return;
    const text = request.trim();
    if (!text) {
      setNote('Type a part to print, or pick one of the requests below.');
      input.current?.focus();
      return;
    }
    setNote('');
    await comparison.run(text);
  }

  function stop() {
    // the Stop button is about to go, so focus moves back to the main button first
    compareButton.current?.focus();
    comparison.stop();
  }

  function switchTo(next: Mode) {
    comparison.reset();
    setSavedId(null);
    setMode(next);
  }

  function pick(chip: string) {
    setRequest(chip);
    setNote('');
    input.current?.focus();
  }

  const live = mode === 'live' && canRun;
  const toDownload = SIDES.filter((side) => !inBrowser(states[side]));
  const downloadBytes = toDownload.reduce((sum, side) => sum + MODEL_BYTES[side], 0);

  return (
    <div className="compare">
      <div className="compare-intro">
        <h1 className="display" tabIndex={-1}>
          Before vs after training
        </h1>
        <p>
          One request goes to two models: Qwen2.5-Coder-1.5B-Instruct as it comes, and the same model after my fine-tuning.
          {live ? ' Both run here in your browser. ' : ' '}
          Each answer is compiled and put through the print checks on this device, so you can see what the training changed.
        </p>
      </div>

      {live ? (
        <>
          <form className="compare-form" onSubmit={compare} noValidate>
            <label htmlFor="compare-request" className="compare-label">
              Your request
            </label>
            <div className="compare-row">
              <input
                id="compare-request"
                ref={input}
                type="text"
                value={request}
                onChange={(e) => setRequest(e.target.value)}
                placeholder="Wall hook for a 20 mm towel rail"
                autoComplete="off"
                maxLength={500}
              />
              <button ref={compareButton} type="submit" className="eu-main" aria-disabled={running ? true : undefined}>
                {running ? 'Comparing' : toDownload.length > 0 ? `Download ${sizeText(downloadBytes)} and compare` : 'Compare'}
              </button>
              {running && (
                <button type="button" className="eu-quiet" onClick={stop}>
                  Stop
                </button>
              )}
            </div>
            {note && (
              <p role="alert" className="compare-note">
                {note}
              </p>
            )}
          </form>
          <DownloadNote states={states} running={running} onSaved={() => switchTo('saved')} />
          <div className="chips" role="group" aria-labelledby="compare-chips">
            <span className="muted" id="compare-chips">
              Or try
            </span>
            {suggestedRequests.map((chip) => (
              <button key={chip} type="button" className="chip" onClick={() => pick(chip)}>
                {chipLabel(chip)}
              </button>
            ))}
          </div>
        </>
      ) : (
        <SavedPicker
          reason={savedReason(states, canRun)}
          savedId={savedId}
          onPick={showSaved}
          onLive={canRun ? () => switchTo('live') : undefined}
        />
      )}

      {shown && (
        <p className="compare-asked">
          <span className="muted">Request: </span>“{shown}”
        </p>
      )}

      <div className="compare-panels">
        {SIDES.map((side) => (
          <ComparePanel key={side} side={side} step={steps[side]} request={shown} saved={!live} />
        ))}
      </div>

      <div className="compare-numbers">
        <p>
          On 400 test requests, scored once: exact part 13.0% → 27.3%, ready to print 31.8% → 86.8%.{' '}
          <a href={TRAINING_README} target="_blank" rel="noreferrer">
            How I trained it →<span className="visually-hidden"> (opens in a new tab)</span>
          </a>
        </p>
        <p className="muted">
          These same browser copies, on 20 practice requests in Chrome: the untrained model’s code compiled for 12, passed
          the print checks for 3, had the sizes asked for in none and was the exact part in none. After training: 20
          compiled, 20 passed, 20 had the sizes asked for, and 2 were the exact part.
        </p>
        {canRun && (
          <p className="muted">
            Runs on your computer. The first time downloads about {sizeText(MODEL_BYTES.base + MODEL_BYTES.trained)}, then it starts
            in seconds.
          </p>
        )}
      </div>
    </div>
  );
}

function savedReason(states: Record<Side, BrowserModelState>, canRun: boolean): string {
  if (canRun) return 'Nothing to download: these were written by the same two models in our test run.';
  if (states.base.status === 'unsupported' || states.trained.status === 'unsupported') {
    return 'This browser has no WebGPU, so the two models cannot run here.';
  }
  return 'The two models are not set up on this copy of the site yet.';
}

type PickerProps = { reason: string; savedId: string | null; onPick: (row: SavedComparison) => void; onLive?: () => void };

function SavedPicker({ reason, savedId, onPick, onLive }: PickerProps) {
  return (
    <div className="compare-saved">
      <p className="compare-saved-tag mono">Saved answers from our test run</p>
      <p>
        {reason} Both answers to each request were written in Chrome on WebGPU by the same browser copies of the two
        models. Your browser compiles and checks them now. Pick a request:
      </p>
      <div className="chips" role="group" aria-label="Saved requests">
        {savedComparisons.map((row) => (
          <button key={row.id} type="button" className="chip" aria-pressed={row.id === savedId} onClick={() => onPick(row)}>
            {chipLabel(row.request)}
          </button>
        ))}
      </div>
      {onLive && (
        <button type="button" className="button-link" onClick={onLive}>
          Run the two models on my own request
        </button>
      )}
    </div>
  );
}
