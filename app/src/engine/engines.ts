import { bridgeStatus } from './bridge';
import { browserEngine, browserModelStatus } from './browserEngine';
import { claudeCode } from './claudeCode';
import { gemini } from './gemini';
import { gkodModel } from './gkodModel';
import { keyStore, pairingStore } from './keyStore';
import { modelStatus } from './modelServer';
import { engineSettings } from './settings';
import type { Engine, EngineId, EngineProblem } from './types';

export const ENGINES: Record<EngineId, Engine> = { gemini, 'claude-code': claudeCode, gkod: gkodModel, browser: browserEngine };

// The names on the Engine menu.
export const ENGINE_CHOICES: { id: EngineId; label: string }[] = [
  { id: 'gemini', label: 'Gemini (your key)' },
  { id: 'claude-code', label: 'Claude Code (on this Mac)' },
  { id: 'gkod', label: 'GKod model (on this Mac)' },
  { id: 'browser', label: 'GKod model (in this browser)' },
];

export function currentEngine(): Engine {
  return ENGINES[engineSettings.engine()];
}

// Gemini needs the visitor's key; Claude Code needs the bridge's pairing code; our model needs nothing typed; our
// model in the browser needs its download (in the cache, or started in this tab).
export function engineReady(id: EngineId): boolean {
  if (id === 'gkod') return true;
  if (id === 'browser') return ['ready', 'cached', 'starting'].includes(browserModelStatus.snapshot().status);
  return Boolean(id === 'claude-code' ? pairingStore.get() : keyStore.get());
}

export function needsCredential(problem: EngineProblem | 'compile'): problem is 'no-key' | 'bad-key' | 'no-pairing' | 'bad-pairing' | 'no-download' {
  return problem === 'no-key' || problem === 'bad-key' || problem === 'no-pairing' || problem === 'bad-pairing' || problem === 'no-download';
}

// A key Google turned down, or a code the bridge turned down, is not kept, so it is not sent again.
export function forgetTurnedDown(problem: EngineProblem | 'compile') {
  if (problem === 'bad-key') keyStore.forget();
  if (problem === 'bad-pairing') pairingStore.forget();
  // the bridge may have stopped since it was found
  if (problem === 'no-bridge') void bridgeStatus.check();
  // the API or the model server may have stopped
  if (problem === 'no-server') void modelStatus.check();
}
