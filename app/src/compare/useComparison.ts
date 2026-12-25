import { useEffect, useRef, useState } from 'react';
import { BASE_MODEL, baseModelStatus, BROWSER_MODEL, type BrowserModelState, browserModelStatus } from '../engine';
import { compile } from '../scad/client';
import { getPrinter } from '../slicer/printerChoice';
import { build, runComparison, type Side, SIDES, type Step } from './run';
import type { SavedComparison } from './saved';

// The state of one before and after comparison, shared by the home page's "Try it yourself" and the #/compare screen:
// the two browser models, run one after the other on the same request, or two saved answers compiled here.

export const COMPARE_MODELS = { base: baseModelStatus, trained: browserModelStatus };
export const MODEL_BYTES: Record<Side, number> = { base: BASE_MODEL.bytes, trained: BROWSER_MODEL.bytes };
export const IDLE: Record<Side, Step> = { base: { step: 'idle' }, trained: { step: 'idle' } };

export const cantRun = (state: BrowserModelState) => state.status === 'off' || state.status === 'unsupported';
export const inBrowser = (state: BrowserModelState) => state.status === 'cached' || state.status === 'ready' || state.status === 'starting';

// the printer chosen in the Print panel, as on every other screen
export const compileCode = (code: string) => compile(code, {}, { bed: getPrinter().printable });

export function useComparison() {
  const [steps, setSteps] = useState(IDLE);
  // the request the two panels are showing
  const [shown, setShown] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const controller = useRef<AbortController | null>(null);
  // a newer comparison makes the steps of an older one stale
  const ticket = useRef(0);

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

  /** Both models on one request, live in this browser. */
  async function run(request: string) {
    if (running) return;
    const mine = new AbortController();
    controller.current = mine;
    setShown(request);
    setSteps(IDLE);
    setRunning(true);
    await runComparison({ request, models: COMPARE_MODELS, compile: compileCode, signal: mine.signal, onStep: stepper() });
    if (controller.current === mine) controller.current = null;
    setRunning(false);
  }

  /** Two saved answers, compiled and checked here as a live answer is. */
  function showSaved(row: SavedComparison) {
    controller.current?.abort();
    setShown(row.request);
    setSteps(IDLE);
    const onStep = stepper();
    for (const side of SIDES) void build(side, row.answers[side], compileCode, onStep);
  }

  function stop() {
    controller.current?.abort();
  }

  function reset() {
    controller.current?.abort();
    ticket.current += 1;
    setSteps(IDLE);
    setShown(null);
  }

  return { steps, shown, running, run, showSaved, stop, reset };
}
