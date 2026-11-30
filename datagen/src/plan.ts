// Plan-first answers (run 4): a short plan as comments at the top of a part's code, written by program from the part's
// own feature tree. It names the modules the code will build, in order, says which add material and which cut it,
// and lists the named sizes the request did not state (so the model learns to say which sizes it picked).
//
// The plan is comments only: the part, its sizes and its sliders are the same as without it. `datagen plans` proves
// that for every row by compiling both versions.
import { modelOf } from './part.ts';
import type { Fact } from './phrases.ts';
import type { Node } from './scad.ts';
import { bodyShapes } from './shapes/bodies.ts';
import { featureShapes } from './shapes/features.ts';
import type { Tree } from './tree.ts';

/** The modules a list of shapes calls, in order (a shape that is not a plain module call names none). */
function called(nodes: Node[]): string[] {
  return nodes.filter((node) => !node.kids?.length && !node.args?.length).map((node) => `${node.name}()`);
}

const SIZE_LINE = /^([A-Za-z_]\w*) = -?[\d.]+; \/\/ \[/;

/** The named sizes of a part's code: top-level numbers with a slider range, in order. */
export function sizeNames(code: string): string[] {
  const out: string[] = [];
  for (const line of code.split('\n')) {
    if (line.startsWith('/* [Hidden] */')) break;
    const m = SIZE_LINE.exec(line);
    if (m) out.push(m[1]!);
  }
  return out;
}

/** Facts that state a size under another name (as the guess ceiling reads them). */
const STATES: Record<string, string> = { compartment_count: 'divider_count' };

const and = (items: string[]) => (items.length <= 1 ? (items[0] ?? '') : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`);

/** The plan's lines, without the comment marks. */
export function planLines(tree: Tree, code: string, facts: readonly Fact[]): string[] {
  const model = modelOf(tree);
  const body = bodyShapes(tree);
  const built = tree.features.map((feature) => featureShapes(feature, tree, model));
  const start = called(body.adds);
  const adds = built.flatMap((b) => called(b.adds));
  const cuts = [...called(body.cuts), ...built.flatMap((b) => called(b.cuts))];
  const steps = [`make ${and(start) || 'the body'}`];
  if (adds.length) steps.push(`add ${and(adds)}`);
  if (cuts.length) steps.push(`cut ${and(cuts)}`);
  const stated = new Set(facts.flatMap((f) => [f.key, ...(STATES[f.key] ? [STATES[f.key]!] : [])]));
  const picked = sizeNames(code).filter((name) => !stated.has(name));
  return [`Plan: ${steps.join('; ')}.`, `Sizes the request leaves open: ${picked.length ? picked.join(', ') : 'none'}.`];
}

/** The code with the plan right under its title line, then a blank line before the first size's caption. */
export function withPlan(code: string, lines: string[]): string {
  const at = code.indexOf('\n');
  if (at < 0 || !code.startsWith('// ')) throw new Error('The code does not start with a title line.');
  return `${code.slice(0, at)}\n${lines.map((line) => `// ${line}`).join('\n')}${code.slice(at)}`;
}
