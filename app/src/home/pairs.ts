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

export type Pair = { id: string; request: string; chip: string; base: Side; trained: Side };

const pictures = import.meta.glob<string>('./pictures/*.png', { eager: true, query: '?url', import: 'default' });
const notes = notesFile as Record<string, Note>;

function side(measured: Measured, alt: string | null, wrong: string | null): Side {
  const picture = measured.picture ? (pictures[`./pictures/${measured.picture}`] ?? null) : null;
  return { measured, picture, alt: alt ?? '', wrong };
}

const measured = measuredFile.pairs as { id: string; request: string; base: Measured; trained: Measured }[];

// in the order of the notes file: the wall shelf first, as both of its answers have a picture
export const pairs: Pair[] = Object.entries(notes).map(([id, note]) => {
  const row = measured.find((m) => m.id === id);
  if (!row) throw new Error(`${id} is not in saved-pairs.json; run node scripts/saved-pairs.mjs`);
  return {
    id: row.id,
    request: row.request,
    chip: note.chip,
    base: side(row.base, note.baseAlt, note.baseWrong),
    trained: side(row.trained, note.trainedAlt, null),
  };
});

export const sizeText = (size: number[]) => `${size.join(' × ')} mm`;

const FAILED: Record<CheckId, string> = {
  closed: 'It has holes in its surface',
  'fits-bed': 'It is too big for the bed',
  'flat-base': 'It does not sit flat',
  overhang: 'It would sag',
};

export type Status = { ok: boolean; title: string; detail: string };

/** What one side's answer came to, in a few words. */
export function statusOf({ measured: m, wrong }: Side): Status {
  switch (m.status) {
    case 'no-code':
      return { ok: false, title: 'No code', detail: '' };
    case 'no-part':
      return m.line !== null
        ? { ok: false, title: 'Didn’t compile', detail: 'The code has an error' }
        : { ok: false, title: 'No part', detail: 'The code makes no solid shape' };
    case 'fails-checks':
      return { ok: false, title: 'Not ready to print', detail: wrong ?? FAILED[m.checks!.failed[0]!.id] };
    case 'ready':
      return wrong ? { ok: false, title: 'Wrong part', detail: wrong } : { ok: true, title: 'Ready to print', detail: m.size ? sizeText(m.size) : '' };
  }
}
