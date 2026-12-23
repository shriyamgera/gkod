import { savedComparisons } from '../compare/saved';
import notesFile from './saved-pairs-notes.json';
import measuredFile from './saved-pairs.json';

// The six saved before and after pairs on the home page. What each answer did (compiled or not, the print checks, its
// size, its picture) was measured by scripts/saved-pairs.mjs with the site's own compiler and checks, and is read from
// saved-pairs.json; only the words that describe a part (alt text, what is wrong with it) are kept by hand, in
// saved-pairs-notes.json.

type CheckId = 'closed' | 'fits-bed' | 'flat-base' | 'overhang';

export type Measured = {
  status: 'ready' | 'fails-checks' | 'no-part' | 'no-code';
  error: string | null;
  line: number | null;
  checks: { passed: number; total: number; failed: { id: CheckId; detail: string }[] } | null;
  size: number[] | null;
  picture: string | null;
};

type Note = { chip: string; baseAlt: string | null; trainedAlt: string | null; baseWrong: string | null };

export type Side = {
  measured: Measured;
  /** the picture's address in the built site, or null when there is no part */
  picture: string | null;
  alt: string;
  /** what is wrong with a part that prints, in plain words; null when nothing is said */
  wrong: string | null;
};

export type Pair = { id: string; request: string; chip: string; code: string | null; base: Side; trained: Side };

const pictures = import.meta.glob<string>('./pictures/*.png', { eager: true, query: '?url', import: 'default' });
const notes = notesFile as Record<string, Note>;

function side(measured: Measured, alt: string | null, wrong: string | null): Side {
  const picture = measured.picture ? (pictures[`./pictures/${measured.picture}`] ?? null) : null;
  return { measured, picture, alt: alt ?? '', wrong };
}

const measured = measuredFile.pairs as { id: string; request: string; base: Measured; trained: Measured }[];

// in the order of the notes file: the dial knob (run live too) first
export const pairs: Pair[] = Object.entries(notes).map(([id, note]) => {
  const row = measured.find((m) => m.id === id);
  if (!row) throw new Error(`${id} is not in saved-pairs.json; run node scripts/saved-pairs.mjs`);
  return {
    id: row.id,
    request: row.request,
    chip: note.chip,
    // the untrained answer's code, read out as the site reads it, for the excerpt beside a compile error
    code: savedComparisons.find((saved) => saved.id === row.id)?.answers.base.code ?? null,
    base: side(row.base, note.baseAlt, note.baseWrong),
    trained: side(row.trained, note.trainedAlt, null),
  };
});

export const sizeText = (size: number[]) => `${size.join(' × ')} mm`;

const FAILED: Record<CheckId, string> = {
  closed: 'has holes in its surface',
  'fits-bed': 'too big for the bed',
  'flat-base': 'doesn’t sit flat',
  overhang: 'would sag',
};

export type Status = { tone: 'ok' | 'no' | 'warn'; title: string; detail: string };

/** What one side's answer came to, in a few words: for the small cards and the big pair. */
export function statusOf(side: Side): Status {
  const m = side.measured;
  const size = m.size ? sizeText(m.size) : '';
  switch (m.status) {
    case 'no-code':
      return { tone: 'no', title: 'No code', detail: m.error ?? '' };
    case 'no-part':
      return m.line !== null
        ? { tone: 'no', title: 'Didn’t compile', detail: m.error ?? '' }
        : { tone: 'no', title: 'No part', detail: m.error ?? '' };
    case 'fails-checks': {
      const checks = m.checks!;
      return {
        tone: 'no',
        title: `${checks.passed} of ${checks.total} checks`,
        detail: `${size}; ${checks.failed.map((f) => FAILED[f.id]).join(', ')}`,
      };
    }
    case 'ready':
      return side.wrong ? { tone: 'warn', title: 'Prints, wrong part', detail: `${side.wrong}; ${size}` } : { tone: 'ok', title: 'Ready to print', detail: size };
  }
}

/** The lines of code around a compile error (or the start of the code when no line is named), numbered. */
export function codeExcerpt(code: string, line: number | null, count = 10): { n: number; text: string; bad: boolean }[] {
  const lines = code.split('\n');
  const first = line === null ? 0 : Math.max(0, Math.min(line - 5, lines.length - count));
  return lines.slice(first, first + count).map((text, i) => ({ n: first + i + 1, text, bad: first + i + 1 === line }));
}

/** "three answers gave no part at all": counts of the untrained answers, for the Results summary. */
export function beforeCounts(list: Pair[] = pairs) {
  const noPart = list.filter((p) => p.base.measured.status === 'no-part' || p.base.measured.status === 'no-code').length;
  // a part that fails the checks, or one that passes them but is not what was asked for
  const wrong = list.filter((p) => p.base.measured.status === 'fails-checks' || (p.base.measured.status === 'ready' && p.base.wrong !== null)).length;
  const afterReady = list.filter((p) => p.trained.measured.status === 'ready').length;
  return { noPart, wrong, afterReady, total: list.length };
}
