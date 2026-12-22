import type { Report } from '@gkod/checks';
import { describe, expect, it } from 'vitest';
import { readAnswer } from './run';
import { answerMeta, progressText, verdictOf } from './verdict';

const meta = { tokens: 312, finish: 'stop' as const, writeMs: 14_200, loadMs: 3000 };
const answer = readAnswer('```openscad\ncube(1);\n```', meta);
const ok = { ok: true as const, stl: new ArrayBuffer(0), params: [], log: [], ms: 5 };

function report(failing: number): Report {
  const ids = ['closed', 'fits-bed', 'flat-base', 'overhang'] as const;
  return {
    results: ids.map((id, i) => ({ id, ok: i >= failing, title: id, detail: `${id} detail` })),
    ms: 1,
  } as unknown as Report;
}

describe('verdictOf', () => {
  it('says when there was no code', () => {
    expect(verdictOf(readAnswer('Sorry, no.', meta), null)).toMatchObject({ kind: 'no-code', title: 'No code to build' });
  });

  it('waits for the compile and the checks', () => {
    expect(verdictOf(answer, null)).toBeNull();
    expect(verdictOf({ ...answer, compiled: ok }, null)).toBeNull();
  });

  it('gives the compiler’s message when it did not compile', () => {
    const failed = { ok: false as const, error: 'Line 9: Parser error', log: [], ms: 3 };
    expect(verdictOf({ ...answer, compiled: failed }, null)).toEqual({ kind: 'error', title: 'Didn’t compile', detail: 'Line 9: Parser error' });
  });

  it('counts the print checks', () => {
    expect(verdictOf({ ...answer, compiled: ok }, report(0))).toMatchObject({ kind: 'ready', detail: '4 of 4 print checks pass' });
    expect(verdictOf({ ...answer, compiled: ok }, report(2))).toMatchObject({
      kind: 'problems',
      title: '2 of 4 print checks fail',
      problems: ['closed detail', 'fits-bed detail'],
    });
  });
});

describe('progressText', () => {
  it('shows each step with its numbers', () => {
    expect(progressText({ step: 'downloading', loaded: 400_000_000, total: null }, 1_908_318_562)).toBe('Downloading the model: 400 MB of 1.9 GB');
    expect(progressText({ step: 'writing', tokens: 120, ms: 6400 }, 0)).toBe('Writing the code: 120 tokens, 6 s');
    expect(progressText({ step: 'done', answer }, 0)).toBe('');
  });
});

describe('answerMeta', () => {
  it('gives the time for a live answer and the length for both', () => {
    expect(answerMeta(answer)).toBe('14 s · 312 tokens');
    expect(answerMeta({ ...answer, writeMs: null, finish: 'length', tokens: 1024 })).toBe('1024 tokens, cut off at the 1024 token limit');
  });
});
