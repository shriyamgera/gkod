import { useEffect, useId } from 'react';
import {
  BROWSER_MODEL,
  bridgeStatus,
  type BridgeState,
  browserModelStatus,
  type BrowserModelState,
  ENGINE_CHOICES,
  ENGINES,
  type EngineId,
  engineSettings,
  modelStatus,
  type ModelState,
  pairingStore,
  sizeText,
  useBridgeStatus,
  useBrowserModel,
  useEngineChoice,
  useEngineModel,
  useModelStatus,
  usePairingCode,
} from '../engine';
import { bridgeProblem } from './rules';
import './engine-ui.css';

// What the line says when there is only one engine to use.
const ONLY_ENGINE: Record<EngineId, string> = {
  browser: 'GKod model, fine-tuned, runs in this browser',
  gkod: 'GKod model, fine-tuned, on this Mac',
  'claude-code': 'Claude Code, on this Mac',
};

// The engine picker on the start screen, above the prompt. Our model in this browser is the default; the engines on
// the owner's Mac (our model through the GKod API, Claude Code through the bridge) are offered only once they answer
// on this computer, or while one is the engine in use. With one engine there is nothing to pick, so it is a line.
export function EnginePicker({ busy = false }: { busy?: boolean }) {
  const engine = useEngineChoice();
  const bridge = useBridgeStatus();
  const model = useModelStatus();
  const inBrowser = useBrowserModel(browserModelStatus);
  const id = useId();

  useEffect(() => {
    // on this computer's own pages, or once found before, the bridge and the GKod API are looked for at once
    if (bridgeStatus.mayLookOnItsOwn() && bridgeStatus.snapshot().status === 'unknown') void bridgeStatus.check();
    if (modelStatus.mayLookOnItsOwn() && modelStatus.snapshot().status === 'unknown') void modelStatus.check();
  }, []);

  const browserWorks = inBrowser.status !== 'off' && inBrowser.status !== 'unsupported';
  const shown = ENGINE_CHOICES.filter(
    (choice) =>
      choice.id === engine ||
      (choice.id === 'browser' && browserWorks) ||
      (choice.id === 'gkod' && model.status === 'found') ||
      (choice.id === 'claude-code' && bridge.status === 'found'),
  );

  return (
    <div className="engine-pick">
      {shown.length > 1 ? (
        <fieldset className="engine-pick-set" aria-describedby={`${id}-status`}>
          <legend className="engine-pick-name">Engine</legend>
          <div className="engine-pick-row">
            {shown.map((choice) => (
              <label className="engine-pick-opt" key={choice.id}>
                <input
                  type="radio"
                  name={`${id}-engine`}
                  value={choice.id}
                  checked={engine === choice.id}
                  disabled={busy}
                  onChange={() => engineSettings.setEngine(choice.id)}
                />
                <span>{choice.label}</span>
              </label>
            ))}
          </div>
        </fieldset>
      ) : (
        <p className="engine-pick-one">
          <span className="engine-pick-name">Engine:</span> {ONLY_ENGINE[engine]}
        </p>
      )}
      <div id={`${id}-status`} className="engine-pick-status">
        {engine === 'browser' ? (
          <BrowserLine state={inBrowser} />
        ) : engine === 'gkod' ? (
          <ModelLine model={model} />
        ) : (
          <ClaudeLine bridge={bridge} busy={busy} />
        )}
      </div>
      {ENGINES[engine].models.length > 1 && <ModelMenu engine={engine} busy={busy} />}
      <Looks bridge={bridge} model={model} />
    </div>
  );
}

// One short line on our model in this browser. The download itself is offered when Make is pressed.
function BrowserLine({ state }: { state: BrowserModelState }) {
  const size = sizeText(BROWSER_MODEL.bytes);
  if (state.status === 'off' || state.status === 'unsupported') {
    return (
      <p role="status" className="key-message engine-pick-line">
        Our model needs WebGPU (recent Chrome, Edge or Safari), which this browser does not have. The examples below
        work in any browser.
      </p>
    );
  }
  const removable = state.status === 'cached' || state.status === 'ready';
  const line =
    state.status === 'checking'
      ? 'Looking for our model in this browser…'
      : state.status === 'absent'
        ? `Words only. Downloads once (about ${size}) when you make your first part; nothing you type leaves this computer.`
        : state.status === 'downloading'
          ? `Downloading our model: ${sizeText(state.loaded)} of ${state.total ? sizeText(state.total) : size}.`
          : state.status === 'starting'
            ? 'Starting our model on this computer’s graphics chip…'
            : state.status === 'ready'
              ? `Ready on this computer (${state.gpu}). Words only, works offline.`
              : state.status === 'cached'
                ? 'Downloaded. Words only; it starts on this computer’s graphics chip when you make a part.'
                : `The download or start failed: ${state.message}`;
  return (
    <div className="engine-pick-line-row">
      <p role="status" className={state.status === 'error' ? 'key-message engine-pick-line' : 'muted engine-pick-line'}>
        {line}
      </p>
      {removable && (
        <button type="button" className="eu-quiet engine-pick-small" onClick={() => browserModelStatus.forget()}>
          Remove it ({size})
        </button>
      )}
    </div>
  );
}

// What is known about the GKod API and our model behind it, while our model on this Mac is the engine.
function ModelLine({ model }: { model: ModelState }) {
  if (model.status === 'checking' || model.status === 'unknown') {
    return (
      <p role="status" className="muted engine-pick-line">
        {model.status === 'checking' ? 'Looking for the GKod model on this computer…' : 'Our own fine-tuned model, through the GKod API on this Mac. Words only.'}
      </p>
    );
  }
  if (model.status !== 'found') {
    return (
      <p role="status" className="key-message engine-pick-line">
        No GKod API answered on this computer. Our model only runs on the owner’s own Mac.
      </p>
    );
  }
  const { health } = model;
  const problem = !health.on
    ? 'The GKod API is running, but our model is not switched on in it (GKOD_MODEL_URL).'
    : !health.ready
      ? 'The GKod API is running, but its model server is not answering. Start ml/scripts/serve-model.sh.'
      : null;
  return (
    <p role="status" className={problem ? 'key-message engine-pick-line' : 'muted engine-pick-line'}>
      {problem ?? `GKod model found: ${health.model}${health.busy ? ', busy with another part' : ''}.`}
    </p>
  );
}

// What is known about the bridge and the pairing code, while Claude Code is the engine. The code itself is asked for
// when Make is pressed without one.
function ClaudeLine({ bridge, busy }: { bridge: BridgeState; busy: boolean }) {
  const { key: code } = usePairingCode();
  const problem = bridge.status === 'found' ? bridgeProblem(bridge.health) : null;
  const line =
    bridge.status === 'checking'
      ? 'Looking for the GKod bridge on this computer…'
      : bridge.status === 'absent'
        ? 'No GKod bridge answered on this computer. It only runs on the owner’s own Mac.'
        : bridge.status === 'found'
          ? (problem ??
            `Bridge found: Claude Code ${bridge.health.claudeVersion ?? ''}${bridge.health.busy ? ', busy with another part' : ''}. ${code ? 'Paired.' : 'Make a part to pair.'}`)
          : 'Your own Claude Code, through the GKod bridge on this Mac.';
  const warn = bridge.status === 'absent' || problem !== null;
  function forget() {
    pairingStore.forget();
    bridgeStatus.forgetSeen();
  }
  return (
    <div className="engine-pick-line-row">
      <p role="status" className={warn ? 'key-message engine-pick-line' : 'muted engine-pick-line'}>
        {line}
      </p>
      {code && (
        <button type="button" className="eu-quiet engine-pick-small" disabled={busy} onClick={forget}>
          Forget the pairing code
        </button>
      )}
    </div>
  );
}

// A short menu, for an engine with more than one model (Claude Code: Sonnet or Opus).
function ModelMenu({ engine, busy }: { engine: EngineId; busy: boolean }) {
  const chosen = useEngineModel(engine);
  const id = useId();
  return (
    <div className="engine-pick-model">
      <label htmlFor={`${id}-model`}>Model</label>
      <select id={`${id}-model`} value={chosen} disabled={busy} onChange={(event) => engineSettings.setModel(event.target.value, engine)}>
        {ENGINES[engine].models.map((model) => (
          <option key={model.id} value={model.id}>
            {model.note ? `${model.label} (${model.note.toLowerCase()})` : model.label}
          </option>
        ))}
      </select>
    </div>
  );
}

// Quiet buttons to look for the engines on the owner's Mac. Visitors of the public site never see them: only this
// computer's own pages, a browser that found one before, or the owner opening the site with ?bridge (see the README).
function Looks({ bridge, model }: { bridge: BridgeState; model: ModelState }) {
  const lookBridge = bridge.status !== 'found' && bridgeStatus.mayOffer() && !(bridgeStatus.mayLookOnItsOwn() && bridge.status !== 'absent');
  const lookModel = model.status !== 'found' && modelStatus.mayOffer() && !(modelStatus.mayLookOnItsOwn() && model.status !== 'absent');
  if (!lookBridge && !lookModel) return null;
  const nothing = (lookBridge && bridge.status === 'absent') || (lookModel && model.status === 'absent');
  return (
    <div className="engine-pick-looks">
      <div className="engine-pick-line-row">
        {lookModel && <LookButton label="Look for the GKod model on this Mac" checking={model.status === 'checking'} onLook={() => void modelStatus.check()} />}
        {lookBridge && <LookButton label="Look for Claude Code on this Mac" checking={bridge.status === 'checking'} onLook={() => void bridgeStatus.check()} />}
      </div>
      <p role="status" className="muted engine-pick-note">
        {nothing
          ? 'Nothing answered on this computer. These run only on the owner’s own Mac.'
          : 'Only on the owner’s Mac. Your browser may ask to let this page reach apps on this device.'}
      </p>
    </div>
  );
}

function LookButton({ label, checking, onLook }: { label: string; checking: boolean; onLook: () => void }) {
  return (
    <button type="button" className="eu-quiet engine-pick-small" aria-disabled={checking ? true : undefined} onClick={checking ? undefined : onLook}>
      {checking ? 'Looking…' : label}
    </button>
  );
}
