import { titleFromRequest } from '../engine-ui/rules';
import file from './saved-answers.json';
import { type Answer, readAnswer, type Side } from './run';

// Saved comparisons from our test run, for a browser that cannot run the two models (no WebGPU, or a site built
// without their addresses). Both answers were written in Chrome on WebGPU by the same browser copies this screen
// downloads, for practice requests (never the dev or test split). scripts/compare-saved.mjs makes the file. The page
// compiles and checks them here, as it does a live answer.

export type SavedComparison = { id: string; request: string; answers: Record<Side, Answer> };

type SavedSide = { text: string; tokens: number; finish: 'stop' | 'length' };
type SavedFile = { saved: { id: string; split: string; request: string; base: SavedSide; trained: SavedSide }[] };

const side = ({ text, tokens, finish }: SavedSide): Answer => readAnswer(text, { tokens, finish, writeMs: null, loadMs: null });

export const savedComparisons: SavedComparison[] = (file as SavedFile).saved
  .filter((row) => row.split === 'practice')
  .map((row) => ({ id: row.id, request: row.request, answers: { base: side(row.base), trained: side(row.trained) } }));

/** The requests offered as chips: the saved ones, so a visitor without WebGPU sees the same choices. */
export const suggestedRequests = savedComparisons.map((row) => row.request);

export function findSaved(request: string): SavedComparison | undefined {
  const wanted = request.trim();
  return savedComparisons.find((row) => row.request === wanted);
}

/** A chip's words: the request up to its first comma, as "A wall shelf"; the whole request goes in the box. */
export function chipLabel(request: string): string {
  return titleFromRequest(request.split(',')[0] ?? request);
}
