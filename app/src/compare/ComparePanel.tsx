import { useId } from 'react';
import { CheckList } from '../checks-ui/CheckList';
import { CheckIcon, CrossIcon } from '../checks-ui/icons';
import { usePrinterReport } from '../checks-ui/printerReport';
import { viewerMark } from '../checks-ui/wording';
import { BASE_MODEL, BROWSER_MODEL, type BrowserModelState, sizeText } from '../engine';
import { titleFromRequest } from '../engine-ui/rules';
import { compiledModels } from '../models/compiled';
import { modelStore } from '../models/store';
import { Disclosure } from '../part/Disclosure';
import { shownOf } from '../part/liveCompile';
import '../part/part.css';
import { links } from '../router';
import { useChosenPrinter } from '../slicer/printerChoice';
import { Viewer } from '../viewer/Viewer';
import type { Side, Step } from './run';
import { COMPARE_MODELS, inBrowser, MODEL_BYTES } from './useComparison';
import { answerMeta, progressText, type Verdict, verdictOf } from './verdict';
import './compare.css';

// One side of a before and after comparison (the 3D view, how far it got, the verdict, the checks and the code), and
// the note on what a live comparison downloads. Used by the home page's "Try it live" and by the #/compare screen.

const SIDE_TEXT: Record<Side, { title: string; about: string; model: string; label: string }> = {
  base: { title: 'Before training', about: 'Qwen2.5-Coder-1.5B-Instruct, as is', model: BASE_MODEL.id, label: 'From the untrained model' },
  trained: { title: 'After training (GKod)', about: 'The same model with my fine-tuning (run 1)', model: BROWSER_MODEL.id, label: 'First version' },
};

const SIDES: Side[] = ['base', 'trained'];

type PanelProps = { side: Side; step: Step; request: string | null; saved: boolean; heading?: 'h2' | 'h3' };

export function ComparePanel({ side, step, request, saved, heading: Heading = 'h2' }: PanelProps) {
  const text = SIDE_TEXT[side];
  const answer = step.step === 'done' || step.step === 'building' ? step.answer : null;
  const compiled = answer?.compiled?.ok ? answer.compiled : null;
  const report = usePrinterReport(compiled?.checks ?? null, useChosenPrinter());
  const verdict = answer && step.step === 'done' ? verdictOf(answer, report) : null;
  const progress = progressText(step, MODEL_BYTES[side]);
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
        <Heading id={titleId}>{text.title}</Heading>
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
                max={step.total ?? MODEL_BYTES[side]}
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

/** What the first comparison downloads, from what is in this browser already. */
export function downloadLine(states: Record<Side, BrowserModelState>): string {
  const need = SIDES.filter((side) => !inBrowser(states[side]));
  if (need.length === 2) {
    return `The first comparison downloads both models, ${sizeText(MODEL_BYTES.base)} for the untrained one and ${sizeText(MODEL_BYTES.trained)} for mine (${sizeText(MODEL_BYTES.base + MODEL_BYTES.trained)} in all). Your browser keeps them, so next time they start in seconds.`;
  }
  if (need.length === 1) {
    return need[0] === 'base'
      ? `My model is in this browser already. The first comparison downloads the untrained one (${sizeText(MODEL_BYTES.base)}), and your browser keeps it for next time.`
      : `The untrained model is in this browser already. The first comparison downloads mine (${sizeText(MODEL_BYTES.trained)}), and your browser keeps it for next time.`;
  }
  return 'Both models are in this browser already, so they start in seconds.';
}

type NoteProps = { states: Record<Side, BrowserModelState>; running: boolean; onSaved?: () => void; savedLabel?: string };

// How big the download is and what is in the browser already, before anything is fetched.
export function DownloadNote({ states, running, onSaved, savedLabel = 'See saved answers instead' }: NoteProps) {
  const kept = SIDES.filter((side) => states[side].status === 'cached' || states[side].status === 'ready');

  function remove() {
    for (const side of SIDES) COMPARE_MODELS[side].forget();
  }

  return (
    <div className="compare-download">
      <p>{downloadLine(states)}</p>
      <p className="muted">
        They run one after the other, never both at once, so a laptop’s memory is enough. Nothing you type leaves this
        computer.
      </p>
      <div className="compare-download-actions">
        {onSaved && (
          <button type="button" className="button-link" onClick={onSaved} aria-disabled={running ? true : undefined}>
            {savedLabel}
          </button>
        )}
        {kept.length > 0 && !running && (
          <button type="button" className="button-link" onClick={remove}>
            Remove {kept.length === 2 ? 'both models' : 'the model'} from this browser
          </button>
        )}
      </div>
    </div>
  );
}
