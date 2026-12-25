import { useEffect, useRef, useState } from 'react';
import {
  bridgeStatus,
  currentEngine,
  type EngineId,
  type EngineProblem,
  engineReady,
  type EngineRequest,
  ENGINES,
  engineSettings,
  forgetTurnedDown,
  type ImageInput,
  makePart,
  needsCredential,
  useEngineChoice,
} from '../engine';
import { CredentialPanel } from '../engine-ui/CredentialPanel';
import { EnginePicker } from '../engine-ui/EnginePicker';
import { PromptBox } from '../engine-ui/PromptBox';
import { CLAUDE_SLOW_NOTE, otherModel, requestText, titleFromRequest } from '../engine-ui/rules';
import { examples, modelExamples } from '../examples';
import { FigurineStart } from '../figurine/FigurineStart';
import { makeMode, type MakeMode, useMakeMode } from '../figurine/store';
import { Disclosure } from '../part/Disclosure';
import { compiledModels } from '../models/compiled';
import { modelStore } from '../models/store';
import { shownOf } from '../part/liveCompile';
import { links } from '../router';
import { CANCEL_MESSAGE, compile, CRASH_MESSAGE, LOAD_MESSAGE } from '../scad/client';
import { getPrinter } from '../slicer/printerChoice';
import { showExamplesIfAsked } from '../shell/Header';
import { makerHandoff } from '../engine-ui/handoff';

// failures of the compiler itself, which get no repair request
const BROWSER_FAILURES = [CANCEL_MESSAGE, CRASH_MESSAGE, LOAD_MESSAGE];

type Pending = { request: EngineRequest; title: string; text: string };
type Failure = { problem: EngineProblem | 'compile'; message: string; model: string; engine: EngineId };
type KeyAsk = { engine: EngineId; message?: string };

export function MakePage() {
  // words sent from the home page come in once, and are made at once (our model asks before it downloads)
  const [handed] = useState(() => makerHandoff.take());
  const [prompt, setPrompt] = useState(handed ?? '');
  const [image, setImage] = useState<ImageInput | null>(null);
  const [readingPhoto, setReadingPhoto] = useState(false);
  const [keyAsk, setKeyAsk] = useState<KeyAsk | null>(null);
  const [stage, setStage] = useState<string | null>(null);
  // Claude Code takes a minute or two, which the status line says
  const [slow, setSlow] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [note, setNote] = useState('');
  const running = useRef<AbortController | null>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const makeButton = useRef<HTMLButtonElement>(null);
  // only Claude Code on the owner's Mac reads pictures; the GKod model reads words
  const photos = useEngineChoice() === 'claude-code';

  useEffect(() => {
    showExamplesIfAsked();
    if (handed) make();
    return () => {
      running.current?.abort();
      running.current = null;
    };
  }, []);

  function currentJob(): Pending | null {
    const text = requestText(prompt, image !== null);
    if (!text) return null;
    const request: EngineRequest = image ? { kind: 'create', prompt: text, image } : { kind: 'create', prompt: text };
    return { request, text, title: titleFromRequest(text, image !== null) };
  }

  // The request as it is on screen now, or null with a note saying what is missing.
  function jobOrNote(): Pending | null {
    if (readingPhoto) {
      setNote('Wait until the picture is read, then try again.');
      makeButton.current?.focus();
      return null;
    }
    const job = currentJob();
    if (!job) {
      setNote(photos ? 'Type what you want to print, or add a photo.' : 'Type what you want to print.');
      textarea.current?.focus();
    }
    return job;
  }

  function make() {
    const job = jobOrNote();
    if (!job) return;
    const { id } = currentEngine();
    if (engineReady(id)) void run(job);
    else askForKey(id);
  }

  function askForKey(engine: EngineId, message?: string) {
    setFailure(null);
    setNote('');
    setKeyAsk(message ? { engine, message } : { engine });
  }

  // The prompt or picture may have changed while the key panel was open, so the request is read again.
  function keySet() {
    setKeyAsk(null);
    const job = jobOrNote();
    if (job) void run(job);
  }

  function cancelKey() {
    setKeyAsk(null);
    makeButton.current?.focus();
  }

  async function run(job: Pending, chosenModel?: string) {
    running.current?.abort();
    const controller = new AbortController();
    running.current = controller;
    const engine = currentEngine();
    const model = chosenModel ?? engineSettings.model(engine.id);
    const isClaude = engine.id === 'claude-code';
    setKeyAsk(null);
    setFailure(null);
    setNote('');
    setSlow(isClaude);
    setStage(isClaude ? 'Asking Claude Code on this Mac' : 'Writing the code');
    makeButton.current?.focus();

    let compiles = 0;
    const compileFn: typeof compile = async (source, overrides, opts) => {
      compiles += 1;
      setStage('Building the shape');
      const result = await compile(source, overrides, { ...opts, bed: getPrinter().printable });
      if (!result.ok && compiles === 1 && !BROWSER_FAILURES.includes(result.error)) {
        setStage('Fixing a mistake and trying again');
      }
      return result;
    };

    // steps that arrive after Stop or a newer request are not shown
    const onProgress = (step: string) => {
      if (running.current === controller) setStage(step);
    };
    const result = await makePart(engine, job.request, { model, signal: controller.signal, compileFn, onProgress });
    if (running.current !== controller) return;
    running.current = null;
    setStage(null);
    setSlow(false);

    if (result.ok) {
      compiledModels.set(result.code, shownOf(result.result));
      const saved = modelStore.create({
        title: job.title,
        request: job.text,
        code: result.code,
        label: 'First version',
        model: result.model,
        session: result.session,
      });
      window.location.hash = links.model(saved.id);
      return;
    }
    if (result.problem === 'cancelled') {
      setNote('Stopped.');
    } else if (needsCredential(result.problem)) {
      // a pairing code that was turned down is not kept, so it is not sent again
      forgetTurnedDown(result.problem);
      const turnedDown = result.problem === 'bad-pairing';
      askForKey(engine.id, turnedDown ? result.message : undefined);
    } else {
      forgetTurnedDown(result.problem);
      setFailure({ problem: result.problem, message: result.message, model: result.model ?? model, engine: engine.id });
    }
  }

  function stop() {
    // the Stop button is about to go, so focus moves back to the main button first
    makeButton.current?.focus();
    running.current?.abort();
  }

  function tryOther(modelId: string) {
    engineSettings.setModel(modelId, failure?.engine);
    const job = jobOrNote();
    if (job) void run(job, modelId);
  }

  const busy = stage !== null;
  // A limit is per model, so another may still work. Busy is only reported once every model was tried.
  const other = failure?.problem === 'rate-limit' ? otherModel(ENGINES[failure.engine].models, failure.model) : undefined;
  const mode = useMakeMode();

  if (mode === 'figurine') {
    return (
      <div className="start">
        <h1 className="display" tabIndex={-1}>
          What do you want to print?
        </h1>
        <ModeChoice mode={mode} busy={busy} />
        <FigurineStart />
      </div>
    );
  }

  return (
    <div className="start">
      <h1 className="display" tabIndex={-1}>
        What do you want to print?
      </h1>
      {bridgeStatus.mayOffer() && <ModeChoice mode={mode} busy={busy} />}

      <div className="start-make">
        <EnginePicker busy={busy} />
        <PromptBox
          value={prompt}
          onChange={setPrompt}
          image={image}
          onImage={setImage}
          onReading={setReadingPhoto}
          busy={busy}
          onSubmit={make}
          textareaRef={textarea}
          buttonRef={makeButton}
          photo={photos || image ? undefined : null}
        />

        {keyAsk && <CredentialPanel engine={keyAsk.engine} message={keyAsk.message} onSet={keySet} onCancel={cancelKey} />}

        <div className={stage || note ? 'make-status has-text' : 'make-status'}>
          <p role="status">
            {stage ? (
              <>
                <span className="make-spinner" aria-hidden="true" />
                {stage}
              </>
            ) : (
              note
            )}
          </p>
          {stage && (
            <button type="button" className="eu-quiet" onClick={stop}>
              Stop
            </button>
          )}
        </div>
        {stage && slow && <p className="muted make-slow">{CLAUDE_SLOW_NOTE}</p>}

        {failure && (
          <div className="make-problem" role="alert">
            <h2>
              <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
                <path d="M10 1.5 19 18H1z" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
                <path d="M10 7.5v5M10 14.5v2" stroke="currentColor" strokeWidth="1.8" />
              </svg>
              {failure.problem === 'busy' ? `${ENGINES[failure.engine].label} is busy` : 'Could not make the part'}
            </h2>
            <p>{failure.message}</p>
            <div className="make-problem-actions">
              <button type="button" className="eu-quiet" onClick={make}>
                Try again
              </button>
              {other && (
                <button type="button" className="eu-quiet" onClick={() => tryOther(other.id)}>
                  Try {other.label}
                </button>
              )}
            </div>
          </div>
        )}
      </div>

      <section className="start-examples" aria-labelledby="examples">
        <h2 id="examples" tabIndex={-1}>
          Or open an example
        </h2>
        <ul className="example-grid">
          {examples.map((example) => (
            <li key={example.id}>
              <a href={links.part(example.id)}>{example.name}</a>
            </li>
          ))}
        </ul>
        <Disclosure title={`${modelExamples.length} parts the GKod model made`}>
          <p className="start-examples-note muted">
            Saved answers to requests it never saw in training. “New kind” means it never trained on that kind of part: it
            prints, but is not the part asked for.
          </p>
          <ul className="example-list">
            {modelExamples.map((example) => (
              <li key={example.id}>
                <a href={links.part(example.id)}>
                  <span className="example-name">{example.name}</span>
                  <span className="example-meta mono">{example.byModel?.rightPart ? 'exact' : 'new kind'}</span>
                </a>
              </li>
            ))}
          </ul>
        </Disclosure>
      </section>
    </div>
  );
}

// A part (code with sizes) or a figurine (from a picture, made on the owner's Mac).
function ModeChoice({ mode, busy }: { mode: MakeMode; busy: boolean }) {
  return (
    <fieldset className="mode">
      <legend className="visually-hidden">What to make</legend>
      <label className="mode-opt">
        <input type="radio" name="make-mode" value="part" checked={mode === 'part'} onChange={() => makeMode.set('part')} />
        <span>
          <strong>A part</strong>
          <span className="mode-help">Code with sizes you can change</span>
        </span>
      </label>
      <label className="mode-opt">
        <input
          type="radio"
          name="make-mode"
          value="figurine"
          checked={mode === 'figurine'}
          disabled={busy}
          onChange={() => makeMode.set('figurine')}
        />
        <span>
          <strong>A figurine</strong>
          <span className="mode-help">Characters, animals, toys</span>
        </span>
      </label>
    </fieldset>
  );
}
