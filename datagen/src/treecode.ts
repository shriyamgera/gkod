// gkod-datagen tree-code: a part's code from a structure and size values, for the classic-ML model (ML-1). The model
// picks a structure (a template tree from train) and a value for each named size; this puts the values into the tree
// by each size's own path, rounds them to the size's step inside its printable limits, checks the tree with the
// generator's own rules and writes the code with the generator's serializer. So every answer is real generator code,
// with sliders, or a reason it could not be made.
//
// Reads JSON lines on stdin: {"id": "...", "tree": {...}, "values": {"width": 80, ...}, "title": "..."}
// Writes one JSON line per input: {"id", "ok": true, "code", "used": [...], "unused": [...]} or {"id", "ok": false, "reasons"}.
import { createInterface } from 'node:readline';
import type { Path } from './model.ts';
import { modelOf } from './part.ts';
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

export async function main(): Promise<number> {
  const lines = createInterface({ input: process.stdin, crlfDelay: Number.POSITIVE_INFINITY });
  for await (const line of lines) {
    if (!line.trim()) continue;
    const input = JSON.parse(line) as TreeCodeIn;
    process.stdout.write(`${JSON.stringify(treeCode(input))}\n`);
  }
  return 0;
}
