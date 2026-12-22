import { type FormEvent, useEffect, useId, useRef, useState } from 'react';
import { CheckList } from '../checks-ui/CheckList';
import { CheckIcon, CrossIcon } from '../checks-ui/icons';
import { usePrinterReport } from '../checks-ui/printerReport';
import { viewerMark } from '../checks-ui/wording';
import { build, runComparison, type Side, SIDES, type Step } from '../compare/run';
import { chipLabel, type SavedComparison, savedComparisons, suggestedRequests } from '../compare/saved';
import { answerMeta, progressText, type Verdict, verdictOf } from '../compare/verdict';
import '../compare/compare.css';
import { BASE_MODEL, baseModelStatus, BROWSER_MODEL, type BrowserModelState, browserModelStatus, sizeText, useBrowserModel } from '../engine';
import { titleFromRequest } from '../engine-ui/rules';
import { compiledModels } from '../models/compiled';
import { modelStore } from '../models/store';
import { Disclosure } from '../part/Disclosure';
import { shownOf } from '../part/liveCompile';
import '../part/part.css';
import { links } from '../router';
import { compile } from '../scad/client';
import { getPrinter, useChosenPrinter } from '../slicer/printerChoice';
import { Viewer } from '../viewer/Viewer';

// Before vs after training: one request to the untrained model and to ours, both in this browser, side by side.
// Where they cannot run here, saved answers from our test run stand in, compiled and checked here all the same.

const TRAINING_README = 'https://github.com/shriyamgera/gkod#the-fine-tuned-model';

const MODELS = { base: baseModelStatus, trained: browserModelStatus };
const BYTES: Record<Side, number> = { base: BASE_MODEL.bytes, trained: BROWSER_MODEL.bytes };
const IDLE: Record<Side, Step> = { base: { step: 'idle' }, trained: { step: 'idle' } };

const SIDE_TEXT: Record<Side, { title: string; about: string; model: string; label: string }> = {
  base: { title: 'Before training', about: 'Qwen2.5-Coder-1.5B-Instruct, as is', model: BASE_MODEL.id, label: 'From the untrained model' },
  trained: { title: 'After training (GKod)', about: 'The same model with my fine-tuning (run 1)', model: BROWSER_MODEL.id, label: 'First version' },
};

const cantRun = (state: BrowserModelState) => state.status === 'off' || state.status === 'unsupported';
const inBrowser = (state: BrowserModelState) => state.status === 'cached' || state.status === 'ready' || state.status === 'starting';

// the printer chosen in the Print panel, as on every other screen
const compileCode = (code: string) => compile(code, {}, { bed: getPrinter().printable });

type Mode = 'live' | 'saved';

export function ComparePage() {
  const states: Record<Side, BrowserModelState> = { base: useBrowserModel(baseModelStatus), trained: useBrowserModel(browserModelStatus) };
  const canRun = !cantRun(states.base) && !cantRun(states.trained);
  const [mode, setMode] = useState<Mode>(() => (cantRun(baseModelStatus.snapshot()) || cantRun(browserModelStatus.snapshot()) ? 'saved' : 'live'));
  const [request, setRequest] = useState('');
  const [steps, setSteps] = useState(IDLE);
  // the request the two panels are showing
  const [shown, setShown] = useState<string | null>(null);
  const [savedId, setSavedId] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [note, setNote] = useState('');
  const controller = useRef<AbortController | null>(null);
  // a newer comparison makes the steps of an older one stale
  const ticket = useRef(0);
  const input = useRef<HTMLInputElement>(null);
  const compareButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    void baseModelStatus.check();
    void browserModelStatus.check();
    return () => {
      ticket.current += 1;
      controller.current?.abort();
      // the untrained model is of no use on any other screen, so it leaves the GPU with this one
      void baseModelStatus.unload();
    };
  }, []);

  const stepper = () => {
    const mine = ++ticket.current;
    return (side: Side, step: Step) => {
      if (ticket.current === mine) setSteps((prev) => ({ ...prev, [side]: step }));
    };
  };

  function showSaved(row: SavedComparison) {
    controller.current?.abort();
    setSavedId(row.id);
    setShown(row.request);
    setSteps(IDLE);
    const onStep = stepper();
    for (const side of SIDES) void build(side, row.answers[side], compileCode, onStep);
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
    const mine = new AbortController();
    controller.current = mine;
    setNote('');
    setShown(text);
    setSteps(IDLE);
    setRunning(true);
    await runComparison({ request: text, models: MODELS, compile: compileCode, signal: mine.signal, onStep: stepper() });
    if (controller.current === mine) controller.current = null;
    setRunning(false);
  }

  function stop() {
    // the Stop button is about to go, so focus moves back to the main button first
    compareButton.current?.focus();
    controller.current?.abort();
  }

  function switchTo(next: Mode) {
    controller.current?.abort();
    ticket.current += 1;
    setSteps(IDLE);
    setShown(null);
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
  const downloadBytes = toDownload.reduce((sum, side) => sum + BYTES[side], 0);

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
            Runs on your computer. The first time downloads about {sizeText(BYTES.base + BYTES.trained)}, then it starts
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

// How big the download is and what is in the browser already, before anything is fetched.
function DownloadNote({ states, running, onSaved }: { states: Record<Side, BrowserModelState>; running: boolean; onSaved: () => void }) {
  const need = SIDES.filter((side) => !inBrowser(states[side]));
  const kept = SIDES.filter((side) => states[side].status === 'cached' || states[side].status === 'ready');
  let line: string;
  if (need.length === 2) {
    line = `The first comparison downloads both models, ${sizeText(BYTES.base)} for the untrained one and ${sizeText(BYTES.trained)} for mine (${sizeText(BYTES.base + BYTES.trained)} in all). Your browser keeps them, so next time they start in seconds.`;
  } else if (need.length === 1) {
    const [missing] = need;
    line =
      missing === 'base'
        ? `My model is in this browser already. The first comparison downloads the untrained one (${sizeText(BYTES.base)}), and your browser keeps it for next time.`
        : `The untrained model is in this browser already. The first comparison downloads mine (${sizeText(BYTES.trained)}), and your browser keeps it for next time.`;
  } else {
    line = 'Both models are in this browser already, so they start in seconds.';
  }

  function remove() {
    for (const side of SIDES) MODELS[side].forget();
  }

  return (
    <div className="compare-download">
      <p>{line}</p>
      <p className="muted">
        They run one after the other, never both at once, so a laptop’s memory is enough. Nothing you type leaves this
        computer.
      </p>
      <div className="compare-download-actions">
        <button type="button" className="button-link" onClick={onSaved} aria-disabled={running ? true : undefined}>
          See saved answers instead
        </button>
        {kept.length > 0 && !running && (
          <button type="button" className="button-link" onClick={remove}>
            Remove {kept.length === 2 ? 'both models' : 'the model'} from this browser
          </button>
        )}
      </div>
    </div>
  );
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

type PanelProps = { side: Side; step: Step; request: string | null; saved: boolean };

function ComparePanel({ side, step, request, saved }: PanelProps) {
  const text = SIDE_TEXT[side];
  const answer = step.step === 'done' || step.step === 'building' ? step.answer : null;
  const compiled = answer?.compiled?.ok ? answer.compiled : null;
  const report = usePrinterReport(compiled?.checks ?? null, useChosenPrinter());
  const verdict = answer && step.step === 'done' ? verdictOf(answer, report) : null;
  const progress = progressText(step, BYTES[side]);
  const titleId = useId();

  function openInMake() {
    if (!answer?.code || !compiled || !request) return;
    compiledModels.set(answer.code, shownOf(compiled));
    const made = modelStore.create({ title: titleFromRequest(request), request, code: answer.code, label: text.label, model: text.model });
    window.location.hash = links.model(made.id);
  }

  return (
    <section
      className={`compare-panel compare-${side}`}
      aria-labelledby={titleId}
      // for the end-to-end check: how far this side got, and its times
      data-step={step.step}
      data-verdict={verdict?.kind}
      data-load-ms={answer?.loadMs ?? undefined}
      data-write-ms={answer?.writeMs ?? undefined}
      data-tokens={answer?.tokens}
    >
      <div className="compare-panel-head">
        <h2 id={titleId}>{text.title}</h2>
        <p className="muted">{text.about}</p>
      </div>

      <div className="compare-view">
        <Viewer
          stl={compiled?.stl ?? null}
          busy={step.step === 'building'}
          busyText="Building"
          note={viewerNote(step, verdict)}
          mark={viewerMark(report, false)}
        />
      </div>

      <div className="compare-body">
        <p className="visually-hidden" aria-live="polite">
          {announcement(text.title, step, verdict)}
        </p>
        {progress && (
          <div className="compare-progress">
            <p>
              {step.step !== 'stopped' && step.step !== 'failed' && <span className="make-spinner" aria-hidden="true" />}
              {progress}
            </p>
            {step.step === 'downloading' && (
              <progress
                className="browser-progress"
                aria-label={`Downloading the ${side === 'base' ? 'untrained' : 'trained'} model`}
                max={step.total ?? BYTES[side]}
                value={step.loaded}
              />
            )}
          </div>
        )}
        {verdict && <VerdictBox verdict={verdict} />}
        {answer && (
          <p className="mono muted compare-meta">
            {answerMeta(answer)}
            {saved ? ' · saved answer' : ''}
          </p>
        )}
        {answer && (
          <div className="compare-details">
            <CheckList report={report} />
            <Disclosure title="Show code">
              <pre className="code" tabIndex={0} aria-label={`What the ${side === 'base' ? 'untrained' : 'trained'} model wrote`}>
                {answer.code ?? answer.text}
              </pre>
            </Disclosure>
          </div>
        )}
        {compiled && answer?.code && (
          <button type="button" className="button-quiet compare-open" onClick={openInMake}>
            Open in Make to edit and slice
          </button>
        )}
      </div>
    </section>
  );
}

function VerdictBox({ verdict }: { verdict: Verdict }) {
  const good = verdict.kind === 'ready';
  return (
    <div className={good ? 'compare-verdict compare-verdict-ok' : 'compare-verdict compare-verdict-bad'}>
      <p className="compare-verdict-title">
        {good ? <CheckIcon size={18} /> : <CrossIcon size={18} />}
        {verdict.title}
      </p>
      {verdict.kind === 'problems' ? (
        <ul>
          {verdict.problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      ) : (
        <p className="compare-verdict-detail">{verdict.detail}</p>
      )}
    </div>
  );
}

function viewerNote(step: Step, verdict: Verdict | null): string | undefined {
  if (verdict && verdict.kind !== 'ready' && verdict.kind !== 'problems') return 'No part to show';
  switch (step.step) {
    case 'idle':
      return 'The part shows here';
    case 'waiting':
      return 'Waiting its turn';
    case 'downloading':
      return 'Downloading';
    case 'starting':
      return 'Starting';
    case 'writing':
      return 'Writing the code';
    case 'stopped':
      return 'Stopped';
    case 'failed':
      return 'No part to show';
    default:
      return undefined;
  }
}

// Read out once per step, without the token counts that change every moment.
function announcement(title: string, step: Step, verdict: Verdict | null): string {
  if (verdict) return `${title}: ${verdict.title}.`;
  switch (step.step) {
    case 'idle':
    case 'done':
      return '';
    case 'downloading':
      return `${title}: downloading the model.`;
    case 'writing':
      return `${title}: writing the code.`;
    default:
      return `${title}: ${progressText(step, 0)}`;
  }
}
