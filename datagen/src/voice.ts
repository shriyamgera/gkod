// Everyday wording: the same part asked for the way a person types into a box ("need a pen holder for my desk, 7 cm
// across"). Built from the same phrase pieces as every request (src/phrases.ts), with casual openers, what the part
// is for, centimetres, "about", a radius for a diameter, a screw size for its clearance hole, fewer sizes, lowercase,
// no full stop and a rare typo. Short word pieces only, never whole sentences, and nothing written by a model.
//
// Some pieces are held back (HELD): training rows never use them, so a later "visitor" set can test wording the
// model has not seen.
import { envOf, type Model } from './model.ts';
import { bodyPhrases, type Fact, featurePhrase, type Phrase, SCREW_FOR, type Say } from './phrases.ts';
import type { Request } from './request.ts';
import type { Rng } from './rng.ts';
import { num } from './scad.ts';
import type { Tree } from './tree.ts';
import { article, list, NOUNS, styleOf } from './words.ts';

export const VOICE_VERSION = 'everyday-1';

export type Pieces = 'train' | 'held';

/** How a request starts. */
const OPENERS: Record<Pieces, readonly string[]> = {
  train: ['need', 'i need', 'can you make', 'could you make me', 'make me', 'pls make', 'i want', 'looking for', 'can i get', 'want to print', 'can you design', 'trying to print'],
  held: ['help me make', 'would like', 'could i have', 'gimme'],
};

/** How a request ends. */
const ENDINGS: Record<Pieces, readonly string[]> = {
  train: ['', '', '', '', '', ' pls', ' thanks', ' thx', ' please'],
  held: ['', '', ' ty', ' cheers'],
};

/** "about 80 mm wide". */
const ABOUT: Record<Pieces, readonly string[]> = { train: ['about', 'around', 'roughly'], held: ['approx', 'ish'] };

/** What the part is for, said after its name; none of them changes the shape. */
const PURPOSES: Record<string, Record<Pieces, readonly string[]>> = {
  plate: { train: ['for my workbench', 'for an electronics project', 'to mount a small board', 'for the garage wall'], held: ['for my robot'] },
  bracket: { train: ['for a shelf', 'for the garage', 'to hold up a small shelf', 'for my desk'], held: ['for a bookcase'] },
  channel: { train: ['for under my desk', 'to hide some cables', 'for the cables behind my tv', 'for my desk'], held: ['for the skirting board'] },
  tray: { train: ['for my desk drawer', 'for screws', 'for small parts', 'for the workbench'], held: ['for jewellery'] },
  spacer: { train: ['for a pcb', 'for my project', 'for a raspberry pi', 'for mounting a board'], held: ['for a drone frame'] },
  hook: { train: ['for my keys', 'for the hallway', 'for a bag', 'for headphones'], held: ['for a dog lead'] },
  knob: { train: ['for my amp', 'for a pot', 'for a project box', 'for a lamp'], held: ['for a synth'] },
  clip: { train: ['for my desk', 'for under the table'], held: ['for the car'] },
  shelf: { train: ['for my room', 'for plants', 'for the bathroom', 'for small stuff'], held: ['for figures'] },
  tool_holder: { train: ['for the pegboard', 'for my workshop', 'for the garage'], held: ['for the van'] },
  divider: { train: ['for my drawer', 'for a storage bin', 'for a parts box'], held: ['for my desk drawer'] },
  grommet: { train: ['for my desk', 'for the office desk'], held: ['for my standing desk'] },
  cup: { train: ['for my desk', 'for pens', 'for brushes', 'for the office'], held: ['for makeup brushes'] },
  bit_holder: { train: ['for my toolbox', 'for the workbench', 'for my drill bits'], held: ['for the van'] },
  battery_holder: { train: ['for my drawer', 'for spare batteries', 'for the workshop'], held: ['for the camera bag'] },
};

/** The shares of each change, per request (or per size where said). */
export const VOICE_CHANCES = {
  opener: 0.8,
  purpose: 0.4,
  short: 0.3, // keep at most 2 overall sizes
  cm: 0.35, // a request in cm says each size of 20 mm or more on a whole 5 mm in cm with this chance
  cmRequest: 0.3,
  about: 0.15,
  radius: 0.3,
  screw: 0.5,
  lowercase: 0.5,
  typo: 0.03,
};

const sized = (p: Phrase) => !p.noun && !p.lead;
const onlyFlags = (p: Phrase) => p.facts.length > 0 && p.facts.every((f) => f.unit === 'flag');

/** "70 mm across" said as "radius 35 mm", for a round part's diameter, when the half has at most one decimal. */
function radius(p: Phrase, rng: Rng, unit: string): Phrase {
  const f = p.facts.length === 1 ? p.facts[0]! : null;
  const m = /^([\d.]+) ?mm (across|in diameter|outer diameter|wide|round)$/.exec(p.text);
  if (!f || f.key !== 'diameter' || !m || Number(m[1]) !== f.value) return p;
  const half = f.value / 2;
  if (Math.abs(half * 10 - Math.round(half * 10)) > 1e-9) return p;
  return { ...p, text: rng.chance(0.5) ? `radius ${num(half)}${unit}` : `${num(half)}${unit} radius` };
}

/** "four 4.5 mm holes in the corners" said as "four holes for M4 screws in the corners". */
function screw(p: Phrase): Phrase {
  const d = p.facts.find((f) => f.key.endsWith('hole_d'));
  if (!d || SCREW_FOR[d.value] === undefined) return p;
  const m = `M${SCREW_FOR[d.value]}`;
  const size = `${num(d.value)} ?mm`;
  const one = new RegExp(`^(an?|one) ${size} (countersunk )?(hole|screw hole|mounting hole)\\b`);
  const many = new RegExp(`^(\\w+) ${size} (countersunk )?(holes|screw holes|mounting holes)\\b`);
  const of = new RegExp(`^(\\w+) (countersunk )?(holes?|screw holes?|mounting holes?) of ${size}`);
  let text = p.text;
  if (one.test(text)) text = text.replace(one, (_x, _a, sink) => `${sink ? 'a countersunk' : 'a'} hole for an ${m} screw`);
  else if (many.test(text)) text = text.replace(many, (_x, n, sink) => `${n} ${sink ?? ''}holes for ${m} screws`);
  else if (of.test(text)) text = text.replace(of, (_x, n, sink, noun) => (noun.endsWith('s') ? `${n} ${sink ?? ''}holes for ${m} screws` : `${n} ${sink ?? ''}hole for an ${m} screw`));
  return text === p.text ? p : { ...p, text };
}

/** One adjacent-letter swap in a word of four or more letters, never in a number, a unit or a screw size. */
export function typo(text: string, rng: Rng): string {
  const words = [...text.matchAll(/[a-z]{4,}/g)].filter((m) => !/^(mm|cm)$/.test(m[0]));
  if (!words.length) return text;
  const w = rng.pick(words);
  const i = rng.int(1, w[0].length - 2);
  const word = w[0];
  if (word[i] === word[i + 1]) return text;
  const swapped = word.slice(0, i) + word[i + 1] + word[i] + word.slice(i + 2);
  return text.slice(0, w.index) + swapped + text.slice(w.index! + word.length);
}

function nounsOf(tree: Tree): readonly string[] {
  if (tree.body.kind === 'round' && tree.body.hex) return NOUNS.hexSpacer!;
  if (tree.body.kind === 'clip' && tree.body.cable >= 12) return NOUNS.pipeClip!;
  if (tree.family === 'plate' && !tree.features.some((f) => ['holes', 'slots', 'bosses'].includes(f.kind))) return NOUNS.plate!.filter((n) => n !== 'mounting plate');
  return NOUNS[tree.family] ?? [tree.family];
}

/**
 * A request for the tree in everyday words, and the facts it states. `rng` drives the phrases (as compose does);
 * the changes on top draw from their own children of it.
 */
export function composeEveryday(tree: Tree, model: Model, rng: Rng, pieces: Pieces = 'train'): Request & { changes: string[] } {
  const own = rng.child(7);
  const c = VOICE_CHANCES;
  const changes: string[] = [];
  const style = styleOf(rng);
  if (own.chance(c.cmRequest)) style.cm = { rng: own.child(1), chance: c.cm, unit: style.mm === ' mm' ? ' cm' : 'cm' };
  const say: Say = { rng, s: style, tree, model, env: envOf(model) };
  const noun = rng.pick(nounsOf(tree));
  let body = bodyPhrases(say);
  const features = tree.features.map((f) => featurePhrase(say, f)).filter((p): p is Phrase => p !== null);

  if (own.chance(c.short) && body.filter(sized).length + body.filter((p) => p.noun && !onlyFlags(p)).length > 2) {
    // at most two overall sizes; flags (rounded corners, six flat sides) and what it is for stay
    let kept = 0;
    body = body.filter((p) => p.lead || onlyFlags(p) || (sized(p) && kept++ < 2));
    changes.push('short');
  }
  const before = [...body, ...features];
  const all = before.map((p) => (own.chance(c.screw) ? screw(p) : p)).map((p) => (own.chance(c.radius) ? radius(p, own, style.mm) : p));
  if (all.some((p, i) => p.text.includes('radius') && !before[i]!.text.includes('radius'))) changes.push('radius');
  if (all.some((p, i) => / M\d+ screw/.test(p.text) && !/ M\d+ screw/.test(before[i]!.text))) changes.push('screw');

  const lead = all.filter((p) => p.lead).map((p) => p.text);
  const purposes = PURPOSES[tree.family]?.[pieces];
  if (!lead.length && purposes && own.chance(c.purpose)) {
    lead.push(own.pick(purposes));
    changes.push('purpose');
  }
  let sizes = all.filter(sized).map((p) => p.text);
  if (sizes.length && own.chance(c.about)) {
    const i = own.int(0, sizes.length - 1);
    if (/^\d/.test(sizes[i]!)) {
      sizes = sizes.map((t, k) => (k === i ? `${own.pick(ABOUT[pieces])} ${t}` : t));
      changes.push('about');
    }
  }
  const things = all.filter((p) => p.noun).map((p) => p.text);
  const named = [noun, ...lead].join(' ');
  const opener = own.chance(c.opener) ? own.pick(OPENERS[pieces]) : '';
  const head = opener ? `${opener} ${article(noun)} ${named}` : named;
  const parts = [head, sizes.length ? (own.chance(0.5) ? sizes.join(', ') : list(sizes)) : '', things.length ? `with ${list(things)}` : ''].filter(Boolean);
  let text = parts.join(', ') + own.pick(ENDINGS[pieces]);
  if (/\d ?cm\b/.test(text)) changes.push('cm');
  // all lowercase but screw sizes and one-letter shape words (M4, L bracket, D-shaped), or a capital to start
  if (own.chance(c.lowercase)) text = text.replace(/\b([A-Z])(?![\d-]|\b)/g, (x) => x.toLowerCase());
  else text = text.charAt(0).toUpperCase() + text.slice(1);
  if (own.chance(c.typo)) {
    const t = typo(text, own.child(2));
    if (t !== text) changes.push('typo');
    text = t;
  }
  const facts: Fact[] = all.flatMap((p) => p.facts);
  return { request: text, title: '', facts, changes };
}
