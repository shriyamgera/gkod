import { useEffect } from 'react';
import { type BridgeState, bridgeStatus, useBridgeStatus } from '../engine';
import { WarningIcon } from '../part/LiveStatus';
import { aboutMinutes, type FigurineSettings, totalSeconds } from './engines';

// The figurine's 3D step runs only on the owner's Mac, through the GKod bridge (127.0.0.1). As for the bridge's code
// engine, the public site never looks for the bridge on its own: in Chrome a public page that calls this computer's
// address first asks the visitor for permission. So visitors of the public site see plainly that figurines need the
// local engine; the owner gets a button to look (on this computer's own pages it looks at once).

export type LocalEngine =
  | { kind: 'ready'; busy: boolean }
  | { kind: 'checking' }
  | { kind: 'not-set-up' }
  | { kind: 'absent'; canLook: boolean }
  | { kind: 'not-looked'; canLook: boolean };

/** What the page knows about the figurine engine on this computer. */
export function localEngine(bridge: BridgeState, canLook: boolean): LocalEngine {
  switch (bridge.status) {
    case 'found':
      return bridge.health.figurine.ready ? { kind: 'ready', busy: bridge.health.figurine.busy } : { kind: 'not-set-up' };
    case 'checking':
      return { kind: 'checking' };
    case 'absent':
      return { kind: 'absent', canLook };
    default:
      return { kind: 'not-looked', canLook };
  }
}

/** The bridge's state, looked for at once where the page may do that on its own. */
export function useFigurineBridge(): BridgeState {
  const bridge = useBridgeStatus();
  useEffect(() => {
    if (bridgeStatus.mayLookOnItsOwn() && bridgeStatus.snapshot().status === 'unknown') void bridgeStatus.check();
  }, []);
  return bridge;
}

export function useLocalEngine(): LocalEngine {
  return localEngine(useFigurineBridge(), bridgeStatus.mayOffer());
}

export const NEEDS_ENGINE = 'Figurines need the local engine';

/** The line under the prompt when the engine is there, or the box that says why figurines cannot be made here. */
export function LocalEngineNote({ engine, settings, views = 0 }: { engine: LocalEngine; settings: FigurineSettings; views?: number }) {
  if (engine.kind === 'ready') {
    return (
      <p className="mac-line">
        <span className="dot" aria-hidden="true" />
        <span>
          The 3D step runs on the owner's Mac. It is on now,{' '}
          {engine.busy ? 'busy with another figurine' : 'with nobody waiting'}. A figurine takes{' '}
          {aboutMinutes(totalSeconds(settings, views))}.
        </span>
      </p>
    );
  }
  return <LocalEngineBox engine={engine} />;
}

export function LocalEngineBox({ engine }: { engine: Exclude<LocalEngine, { kind: 'ready' }> }) {
  if (engine.kind === 'checking') {
    return (
      <p role="status" className="make-status has-text fig-looking">
        <span className="make-spinner" aria-hidden="true" />
        Looking for the GKod bridge on this computer…
      </p>
    );
  }
  const canLook = engine.kind !== 'not-set-up' && engine.canLook;
  return (
    <div className="make-problem fig-engine-box" role="status">
      <h2>
        <WarningIcon />
        {engine.kind === 'not-set-up' ? 'No figurine engine on this Mac' : NEEDS_ENGINE}
      </h2>
      <p>
        {engine.kind === 'not-set-up'
          ? 'The GKod bridge is running, but no figurine engine is set up in it. Start the bridge with FIGURINE_COMMAND set (see docs/figurine-bridge.md).'
          : engine.kind === 'absent'
            ? 'No GKod bridge answered on this computer. The 3D step runs only on the owner’s Mac, through the GKod bridge there. Parts still work.'
            : 'The 3D step runs only on the owner’s Mac, through the GKod bridge there, so figurines cannot be made from this page. Parts still work.'}
      </p>
      {canLook && (
        <div className="make-problem-actions">
          <button type="button" className="eu-quiet" onClick={() => void bridgeStatus.check()}>
            {engine.kind === 'absent' ? 'Look again' : 'Look for the figurine engine on this Mac'}
          </button>
        </div>
      )}
      {canLook && engine.kind === 'not-looked' && (
        <p className="muted fig-look-note">Your browser may ask to let this page reach apps on this device.</p>
      )}
    </div>
  );
}
