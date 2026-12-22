import cableClip from './cable_clip.scad?raw';
import phoneStand from './phone_stand.scad?raw';
import testCube from './test_cube.scad?raw';
import wallHook from './wall_hook.scad?raw';

import saved from './model-examples.json';

/** A part the GKod model made: the request it was given and how its answer scored against the reference part. */
export type ByModel = { request: string; rightPart: boolean; newFamily: boolean; overlap: number };

export type Example = { id: string; name: string; source: string; byModel?: ByModel };

export const examples: Example[] = [
  { id: 'phone_stand', name: 'Phone stand', source: phoneStand },
  { id: 'wall_hook', name: 'Wall hook', source: wallHook },
  { id: 'cable_clip', name: 'Cable clip', source: cableClip },
  { id: 'test_cube', name: 'Test cube', source: testCube },
];

// Saved answers of our own fine-tuned model on dev requests, picked by ml/scripts/demo-examples.py (never by hand):
// per family the first exactly right part in a fixed order, and for each family it never trained on the first answer
// that prints. They open like the examples above: compiled here, with sliders, no download and no server.
export const modelExamples: Example[] = saved.examples.map((e) => ({
  id: e.id,
  name: e.name,
  source: e.source,
  byModel: { request: e.request, rightPart: e.right_part, newFamily: e.why === 'new family', overlap: e.iou },
}));

/** The saved row the model examples come from, for the page's small print. */
export const modelExamplesRow = saved.row;

export function findExample(id: string) {
  return examples.find((example) => example.id === id) ?? modelExamples.find((example) => example.id === id);
}

// Counts the sizes a part exposes: top-level numbers with a customizer range, e.g. "width = 80; // [40:1:160]".
export function countSizes(source: string): number {
  return source.split('\n').filter((line) => /^[a-z_]\w*\s*=\s*-?[\d.]+\s*;\s*\/\/\s*\[[^\]]+\]/i.test(line)).length;
}
