// gkod-datagen tree-code: a part's code from a structure and size values, for the classic-ML model (ML-1). The model
// picks a structure (a template tree from train) and a value for each named size; this puts the values into the tree
// by each size's own path, rounds them to the size's step inside its printable limits, checks the tree with the
// generator's own rules and writes the code with the generator's serializer. So every answer is real generator code,
// with sliders, or a reason it could not be made.
//
// edit-code: the code of a part after an edit, for the classic model's edits (ML-3). It finds the part behind the
// current code among candidate structures (the one the serializer writes back as the same code), applies the operation
// with the generator's own edit, and writes the result the site's way.
//
// tree-code reads JSON lines on stdin: {"id": "...", "tree": {...}, "values": {"width": 80, ...}, "title": "..."}
// edit-code reads {"id", "code", "trees": [...], "op": {...}} and writes {"id", "ok": true, "code"} or {"id", "ok": false, "reason"}.
// code-tree reads {"id", "code", "trees": [...]} and writes {"id", "tree": {...} or null}: the part behind a piece of code.
// Writes one JSON line per input: {"id", "ok": true, "code", "used": [...], "unused": [...]} or {"id", "ok": false, "reasons"}.
import { createInterface } from 'node:readline';
import { buildB } from './edits/build.ts';
import { applyOp, type EditOp } from './edits/ops.ts';
import type { Path } from './model.ts';
import { modelOf } from './part.ts';
import { rangesOf } from './ranges.ts';
import { serialize } from './serialize.ts';
import type { Tree } from './tree.ts';
import { validate } from './validate.ts';

export type TreeCodeIn = { id: string; tree: Tree; values: Record<string, number>; title: string };
export type TreeCodeOut =
  | { id: string; ok: true; code: string; used: string[]; unused: string[] }
  | { id: string; ok: false; reasons: string[] };

function setAt(tree: Tree, path: Path, value: number): void {
  let node: Record<string | number, unknown> = tree as unknown as Record<string, unknown>;
  for (const key of path.slice(0, -1)) node = node[key] as Record<string | number, unknown>;
  node[path.at(-1)!] = value;
}

/** A value on the size's step grid, inside its printable limits. */
export function snap(value: number, step: number, lo: number, hi: number): number {
  const on = Math.round(value / step) * step;
  const clamped = Math.min(hi, Math.max(lo, on));
  return Number(clamped.toFixed(6));
}

export function treeCode(input: TreeCodeIn): TreeCodeOut {
  const tree = structuredClone(input.tree);
  const used: string[] = [];
  try {
    for (const size of modelOf(tree).sizes) {
      const want = input.values[size.name];
      if (want === undefined || !Number.isFinite(want)) continue;
      setAt(tree, size.path, snap(want, size.step, size.lo, size.hi));
      used.push(size.name);
    }
  } catch (error) {
    return { id: input.id, ok: false, reasons: [`The structure has no model: ${(error as Error).message}`] };
  }
  const reasons = validate(tree);
  if (reasons.length) return { id: input.id, ok: false, reasons };
  const written = serialize(tree, input.title);
  if ('reason' in written) return { id: input.id, ok: false, reasons: [written.reason] };
  const unused = Object.keys(input.values).filter((name) => !used.includes(name));
  return { id: input.id, ok: true, code: written.code, used, unused };
}

const SIZE = /^([A-Za-z_]\w*) = (-?[\d.]+); \/\/ \[/;

/** The named sizes of a part's code, in order, up to the hidden values. */
function codeSizes(code: string): Map<string, number> {
  const out = new Map<string, number>();
  for (const line of code.split('\n')) {
    if (line.startsWith('/* [Hidden] */')) break;
    const m = SIZE.exec(line);
    if (m) out.set(m[1]!, Number(m[2]));
  }
  return out;
}

export type EditCodeIn = { id: string; code: string; trees: Tree[]; op: EditOp };
export type EditCodeOut = { id: string; ok: true; code: string; title: string } | { id: string; ok: false; reason: string };

/**
 * The tree of a part's code: the first candidate that, with the code's own sizes put in, the serializer writes as the
 * very same code. `candidates` are structures (templates from train); null when none gives the code back.
 */
export function treeOfCode(code: string, candidates: readonly Tree[]): Tree | null {
  const lines = code.trimEnd().split('\n');
  const title = (lines[0] ?? '').replace(/^\/\/ /, '');
  const sizes = codeSizes(code);
  if (!title || !sizes.size) return null;
  for (const candidate of candidates) {
    const tree = structuredClone(candidate);
    try {
      const own = modelOf(tree).sizes;
      if (own.length !== sizes.size || own.some((s) => !sizes.has(s.name))) continue;
      for (const s of own) setAt(tree, s.path, sizes.get(s.name)!);
      const written = serialize(tree, title);
      if (!('reason' in written) && written.code.trimEnd() === lines.join('\n')) return tree;
    } catch {
      // a candidate that cannot hold these sizes is not this part
    }
  }
  return null;
}

/** The edited part's code, by the generator's own edit: apply the operation, keep the slider ranges that still hold. */
export function editCode(input: EditCodeIn): EditCodeOut {
  const tree = treeOfCode(input.code, input.trees);
  if (!tree) return { id: input.id, ok: false, reason: 'the code is not a part this knows' };
  try {
    const model = modelOf(tree);
    const before = rangesOf(model);
    if ('reason' in before) return { id: input.id, ok: false, reason: before.reason };
    const next = applyOp(tree, model, input.op);
    const title = input.code.split('\n')[0]!.replace(/^\/\/ /, '');
    const built = buildB({ title, part_seed: 0 }, before.params, next);
    if ('reason' in built) return { id: input.id, ok: false, reason: built.reason };
    return { id: input.id, ok: true, code: built.code, title: built.title };
  } catch (error) {
    return { id: input.id, ok: false, reason: (error as Error).message };
  }
}

export type Command = 'tree-code' | 'edit-code' | 'code-tree';

export async function main(command: Command = 'tree-code'): Promise<number> {
  const lines = createInterface({ input: process.stdin, crlfDelay: Number.POSITIVE_INFINITY });
  for await (const line of lines) {
    if (!line.trim()) continue;
    const input = JSON.parse(line);
    const out =
      command === 'code-tree'
        ? { id: input.id, tree: treeOfCode(input.code, input.trees) }
        : command === 'edit-code'
          ? editCode(input as EditCodeIn)
          : treeCode(input as TreeCodeIn);
    process.stdout.write(`${JSON.stringify(out)}\n`);
  }
  return 0;
}
