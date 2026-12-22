import { bridgeStatus } from './bridge';
import { browserEngine, browserModelStatus } from './browserEngine';
import { claudeCode } from './claudeCode';
import { gkodModel } from './gkodModel';
import { pairingStore } from './keyStore';
import { modelStatus } from './modelServer';
import { engineSettings } from './settings';
import type { Engine, EngineId, EngineProblem } from './types';

export const ENGINES: Record<EngineId, Engine> = { browser: browserEngine, 'claude-code': claudeCode, gkod: gkodModel };

// The names on the engine picker, in its order: our model in the browser first, as it is the default.
export const ENGINE_CHOICES: { id: EngineId; label: string }[] = [
  { id: 'browser', label: 'GKod model (in this browser)' },
  { id: 'gkod', label: 'GKod model (on this Mac)' },
  { id: 'claude-code', label: 'Claude Code (on this Mac)' },
];

export function currentEngine(): Engine {
  return ENGINES[engineSettings.engine()];
}

// Claude Code needs the bridge's pairing code; our model on this Mac needs nothing typed; our model in the browser
// needs its download (in the cache, or started in this tab).
export function engineReady(id: EngineId): boolean {
  if (id === 'gkod') return true;
  if (id === 'browser') return ['ready', 'cached', 'starting'].includes(browserModelStatus.snapshot().status);
  return Boolean(pairingStore.get());
}

export function needsCredential(problem: EngineProblem | 'compile'): problem is 'no-pairing' | 'bad-pairing' | 'no-download' {
  return problem === 'no-pairing' || problem === 'bad-pairing' || problem === 'no-download';
}

// A code the bridge turned down is not kept, so it is not sent again.
export function forgetTurnedDown(problem: EngineProblem | 'compile') {
  if (problem === 'bad-pairing') pairingStore.forget();
  // the bridge may have stopped since it was found
  if (problem === 'no-bridge') void bridgeStatus.check();
  // the API or the model server may have stopped
  if (problem === 'no-server') void modelStatus.check();
}
