// The flat sketch of a part's main body (run 5a, step 1), written by program from the part's own feature tree: the
// outline the body is made from, the named sizes that outline uses and nothing else, extruded 1 mm so it compiles and can
// be checked like any part. A body drawn from a 2D outline (or a side view) uses that very module; a round body, which
// the generator writes with cylinders, gets its footprint.
//
// And the main body on its own (run 5b, step 2): the part's code with its features left out.
import { modelOf } from './part.ts';
import { rangesOf } from './ranges.ts';
import { type Arg, call, circle, cos, difference, div, type Expr, linearExtrude, type Module, type Node, print, ref, refs, union } from './scad.ts';
import { FN, usesCurves } from './serialize.ts';
import { bodyShapes } from './shapes/bodies.ts';
import type { Tree } from './tree.ts';

export const SKETCH_HEIGHT = 1;

/** The modules that are already the body's 2D outline, by name. */
const FLAT = ['outline', 'profile'];

const ring = (outer: Node, inner: string) => difference(outer, circle(ref(inner)));
const sided = (node: Node, fn: number): Node => ({ ...node, named: [...(node.named ?? []), ['$fn', fn]] });

function footprint(tree: Tree): Node {
  const body = tree.body;
  switch (body.kind) {
    case 'round':
      return ring(body.hex ? sided(circle(div(ref('across_flats'), cos(30))), 6) : circle(ref('diameter')), 'bore_d');
    case 'sleeve':
      return ring(circle(ref('diameter')), 'inner_d');
    case 'knob':
      return circle(ref('diameter'));
    case 'cup':
      return body.sides ? sided(circle(ref('diameter')), body.sides) : circle(ref('diameter'));
    default:
      throw new Error(`There is no sketch for a ${body.kind} body.`);
  }
}

export function sketchModule(tree: Tree): Module {
  const own = bodyShapes(tree).modules.find((module) => FLAT.includes(module.name));
  return own ?? { name: 'outline', body: [footprint(tree)] };
}

function argRefs(value: Arg, into: Set<string>): void {
  if (Array.isArray(value)) for (const inner of value) argRefs(inner, into);
  else if (typeof value !== 'boolean') refs(value, into);
}

/** Every name a list of statements reads. */
export function namesIn(nodes: Node[], into: Set<string> = new Set()): Set<string> {
  for (const node of nodes) {
    for (const value of node.args ?? []) argRefs(value, into);
    for (const [, value] of node.named ?? []) argRefs(value, into);
    for (const [, list] of node.loops ?? []) {
      if (Array.isArray(list)) for (const e of list) refs(e, into);
      else [list.from, list.to].forEach((e: Expr) => refs(e, into));
    }
    namesIn(node.kids ?? [], into);
  }
  return into;
}

/** Code made of some of the part's modules, with only the named sizes and worked-out values they read. */
function codeOf(tree: Tree, title: string, modules: Module[], main: Node[]): { code: string } | { reason: string } {
  // the whole part's model, so a size has the same slider here as in the part
  const model = modelOf(tree);
  const ranges = rangesOf(model);
  if ('reason' in ranges) return ranges;
  const nodes = [...modules.flatMap((module) => module.body), ...main];
  const used = namesIn(nodes);
  // worked-out values bring in the sizes they are worked out from (later ones may read earlier ones)
  for (const d of [...model.derived].reverse()) if (used.has(d.name)) refs(d.value, used);
  return {
    code: print({
      title,
      params: ranges.params.filter((p) => used.has(p.name)),
      hidden: [...(usesCurves(nodes) ? [{ name: '$fn', value: FN }] : []), ...model.derived.filter((d) => used.has(d.name))],
      modules,
      main,
    }),
  };
}

/** The sketch's code for a part, titled after the part, or the reason it has none. */
export function sketchCode(tree: Tree, title: string): { code: string } | { reason: string } {
  const module = sketchModule(tree);
  return codeOf(tree, `${title}: flat outline`, [module], [linearExtrude(SKETCH_HEIGHT, call(module.name))]);
}

/** The code of a part's main body alone, without its features, titled after the part, or the reason it has none. */
export function bodyCode(tree: Tree, title: string): { code: string } | { reason: string } {
  const { modules, adds, cuts } = bodyShapes(tree);
  const solid = adds.length === 1 ? adds[0]! : union(...adds);
  return codeOf(tree, `${title}: main body`, modules, [cuts.length ? difference(solid, ...cuts) : solid]);
}
