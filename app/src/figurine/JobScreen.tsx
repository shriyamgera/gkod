import { useRef, useState } from 'react';
import { bridgeStatus } from '../engine';
import { PairingPanel } from '../engine-ui/PairingPanel';
import { WarningIcon } from '../part/LiveStatus';
import '../part/part.css';
import { links } from '../router';
import { type Failure, figurineClient } from './api';
import { DEFAULT_SETTINGS, modelName } from './engines';
import { clock, formatDuration, leftText, secondsLeft, stepRows } from './progress';
import { PartsResultView } from './PartsResultView';
import { ResultView } from './ResultView';
import { jobPictures, startJob } from './startJob';
import { figurineDraft, jobMemory, makeMode, type SavedJob } from './store';
import { useJob } from './useJob';
import './figurine.css';

const CHECK = (
  <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
    <path d="M3 9.5l4 4 8-9" fill="none" stroke="currentColor" strokeWidth="2.4" />
  </svg>
);

/** One figurine job on the bridge: making it, then the result, or why it stopped. */
export function JobScreen({ jobId }: { jobId: string }) {
  const remembered = jobMemory.get(jobId);
  // a job started in another browser: the bridge knows it, this page does not know how it was made
  const saved: SavedJob = remembered ? { ...remembered, settings: { ...DEFAULT_SETTINGS, ...remembered.settings } } : {
    jobId,
    title: 'Your figurine',
    fromPicture: true,
    pictureName: '',
    thumb: null,
    settings: DEFAULT_SETTINGS,
    views: [],
    startedAt: Date.now(),
    marks: {},
  };
  const { view, stop, again } = useJob(figurineClient, jobId);
  const { status, problem } = view;

  if (status?.state === 'done' && view.mesh) {
    // the bridge says whether it is in pieces, so this holds for a job started in another browser too
    return status.parts ? (
      <PartsResultView saved={saved} known={remembered !== undefined} plate={view.mesh} parts={status.parts} tookMs={status.ms} />
    ) : (
      <ResultView saved={saved} known={remembered !== undefined} stl={view.mesh} tookMs={status.ms} />
    );
  }

  return (
    <div className="part">
      <div className="part-head">
        <div className="part-heading">
          <a className="back-link" href={links.figurine}>
            ← Picture
          </a>
          <div className="part-title">
            <h1 className="display" tabIndex={-1}>
              {saved.title}
            </h1>
            <span className="mono muted">Step 2 of 2: making the figurine</span>
          </div>
        </div>
      </div>

      <div className="part-columns">
        <MakingStage saved={saved} phase={status ? (status.state === 'running' ? (status.step ?? 'cutout') : status.state) : 'cutout'} />
        <aside className="part-side side-block" aria-label="Steps">
          {problem && (problem.problem === 'no-pairing' || problem.problem === 'bad-pairing') ? (
            <AskCode message={problem.problem === 'bad-pairing' ? problem.message : undefined} onSet={again} />
          ) : problem && !status ? (
            <BridgeProblem problem={problem} onRetry={again} />
          ) : status ? (
            <Making saved={saved} view={view} onStop={stop} onRetry={again} />
          ) : (
            <p className="make-status has-text" role="status">
              <span className="make-spinner" aria-hidden="true" />
              Asking the bridge how it is going
            </p>
          )}
        </aside>
      </div>
    </div>
  );
}

const PHASES: Record<string, string> = { cutout: 'cut', shape: 'shape', surface: 'clay', cleanup: 'clay', check: 'clay' };

/** The picture, fading into clay as the steps go on; the real figurine comes on the next screen. */
function MakingStage({ saved, phase }: { saved: SavedJob; phase: string }) {
  const picture = jobPictures.get(saved.jobId) ?? saved.thumb;
  const step = PHASES[phase] ?? 'end';
  const label: Record<string, string> = {
    cutout: 'Cutting out the picture',
    shape: 'Making the 3D shape',
    surface: 'Adding the surface',
    cleanup: 'Cleaning up the mesh',
    check: 'Checking it will print',
    done: 'Done',
    failed: 'Stopped by a problem',
    cancelled: 'Stopped',
  };
  return (
    <section className="part-view" aria-label="The figurine so far">
      <div className="mk-stage" data-phase={step}>
        {picture ? <img className="mk-picture" src={picture} alt="" /> : null}
      </div>
      <div className="viewer-summary">
        <span>{label[phase] ?? ''}</span>
        <span className="mono muted">Owner's Mac · {modelName(saved.settings.engine, saved.views.length)}</span>
      </div>
    </section>
  );
}

type MakingProps = { saved: SavedJob; view: ReturnType<typeof useJob>['view']; onStop: () => Promise<Failure | null>; onRetry: () => void };

function Making({ saved, view, onStop, onRetry }: MakingProps) {
  const status = view.status!;
  const [stopProblem, setStopProblem] = useState<string | null>(null);
  const [restart, setRestart] = useState<Failure | null>(null);
  const [restarting, setRestarting] = useState(false);
  const stopButton = useRef<HTMLButtonElement>(null);
  const views = saved.views.length;
  const rows = stepRows(status, view.marks, view.elapsedMs, saved.settings, views);
  const running = status.state === 'running';
  const left = secondsLeft(status, view.marks, view.elapsedMs, saved.settings, views);
  const draft = figurineDraft.get();
  // the same picture is still in this tab, so it can be started again as it was
  const canRestart = draft.picture !== null && jobPictures.get(saved.jobId) === draft.picture.url;

  async function stop() {
    setStopProblem(null);
    const failed = await onStop();
    if (failed) setStopProblem(failed.message);
  }

  async function startAgain() {
    const bridge = bridgeStatus.snapshot();
    if (bridge.status !== 'found') {
      void bridgeStatus.check();
      setRestart({ ok: false, problem: 'no-bridge', message: 'The GKod bridge is not answering on this Mac. Start it, then try again.' });
      return;
    }
    setRestarting(true);
    const started = await startJob(figurineClient, { ...draft, settings: saved.settings, picked: true }, bridge.health);
    setRestarting(false);
    if (started.ok) window.location.hash = links.figurineJob(started.jobId);
    else setRestart(started);
  }

  return (
    <>
      <ol className="fig-steps" aria-label="Steps">
        {rows.map((row) => (
          <li key={row.name} data-s={row.state}>
            <span className="st-icon">
              {row.state === 'done' ? CHECK : row.state === 'now' ? <span className="make-spinner" aria-hidden="true" /> : <span className="st-ring" />}
            </span>
            <span className="st-text">
              <strong>
                {row.label}
                <span className="visually-hidden">{row.state === 'done' ? ', done' : row.state === 'now' ? ', running' : ', to come'}</span>
              </strong>
              <span className="st-help">{row.help}</span>
            </span>
            <span className={row.state === 'wait' ? 'st-time mono muted' : 'st-time mono'}>{row.time}</span>
          </li>
        ))}
      </ol>
      <div className="progress-row">
        <span>
          Time so far <strong className="mono">{clock(view.elapsedMs / 1000)}</strong>
        </span>
        <span className="muted">{running ? leftText(left, running) : status.state === 'done' ? 'done' : ''}</span>
      </div>
      <div
        className="bar"
        role="progressbar"
        aria-label="Figurine progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(status.pct)}
      >
        <span style={{ width: `${status.pct}%` }} />
      </div>

      <p className="make-status has-text" role="status">
        {status.state === 'done'
          ? view.meshProblem
            ? view.meshProblem.message
            : `Done in ${formatDuration(status.ms / 1000)}. Fetching the figurine from the bridge.`
          : status.state === 'cancelled'
            ? 'Stopped. Nothing is kept.'
            : view.problem
              ? `${view.problem.message} Trying again.`
              : ''}
      </p>

      {status.state === 'failed' && (
        <div className="make-problem" role="alert">
          <h2>
            <WarningIcon />
            Could not make the figurine
          </h2>
          <p>{status.error?.message ?? 'The figurine engine stopped with an error.'}</p>
          <div className="make-problem-actions">
            {canRestart && (
              <button type="button" className="eu-quiet" onClick={() => void startAgain()} aria-disabled={restarting ? true : undefined}>
                {restarting ? 'Starting…' : 'Try again'}
              </button>
            )}
            <a className="eu-quiet" href={links.figurine}>
              Try another picture
            </a>
          </div>
        </div>
      )}

      {status.state === 'done' && view.meshProblem && (
        <div className="make-problem-actions">
          <button type="button" className="eu-quiet" onClick={onRetry}>
            Fetch it again
          </button>
        </div>
      )}

      {running && (
        <div className="fig-stop">
          <button ref={stopButton} type="button" className="eu-quiet" onClick={() => void stop()} aria-disabled={view.stopping ? true : undefined}>
            {view.stopping ? 'Stopping…' : 'Stop'}
          </button>
          <span className="muted">You can close this tab and come back; it keeps going.</span>
        </div>
      )}
      {stopProblem && <p className="key-message">{stopProblem}</p>}

      {status.state === 'cancelled' && (
        <div className="fig-stop">
          {canRestart ? (
            <button type="button" className="eu-quiet" onClick={() => void startAgain()} aria-disabled={restarting ? true : undefined}>
              {restarting ? 'Starting…' : 'Start again'}
            </button>
          ) : (
            <a className="eu-quiet" href={links.figurine}>
              Back to the picture
            </a>
          )}
          <a className="back-link" href={links.start} onClick={() => makeMode.set('figurine')}>
            New figurine
          </a>
        </div>
      )}
      {restart && (
        <div className="make-problem" role="alert">
          <h2>
            <WarningIcon />
            {restart.problem === 'busy' ? 'The figurine engine is busy' : 'Could not start the figurine'}
          </h2>
          <p>{restart.message}</p>
        </div>
      )}

      {running && (
        <p className="muted fig-small">The times still to come are estimates from real runs on the owner's Mac.</p>
      )}
    </>
  );
}

function AskCode({ message, onSet }: { message?: string; onSet: () => void }) {
  return (
    <section className="key-inline fig-key" aria-label="Pairing code">
      <PairingPanel
        title="Pair with the bridge on this Mac"
        message={message ?? 'The bridge needs its pairing code before it says how the figurine is going.'}
        autoFocus
        onCodeSet={onSet}
      />
    </section>
  );
}

function BridgeProblem({ problem, onRetry }: { problem: Failure; onRetry: () => void }) {
  const gone = problem.problem === 'no-job';
  return (
    <div className="make-problem" role="alert">
      <h2>
        <WarningIcon />
        {gone ? 'This figurine is gone' : 'Cannot reach the figurine engine'}
      </h2>
      <p>{problem.message}</p>
      <div className="make-problem-actions">
        {!gone && (
          <button type="button" className="eu-quiet" onClick={onRetry}>
            Try again
          </button>
        )}
        <a className="eu-quiet" href={links.start} onClick={() => makeMode.set('figurine')}>
          New figurine
        </a>
      </div>
    </div>
  );
}
