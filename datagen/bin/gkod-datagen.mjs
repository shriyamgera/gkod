#!/usr/bin/env node
// gkod-datagen: program-built training parts, with requests, code, compile and check labels.
// gkod-datagen edits: edit pairs made from those parts.
// gkod-datagen sets: the frozen train, dev and test sets, their check, and the training extension.
// gkod-datagen wording: everyday wording for a share of the parts, as an overlay.
// gkod-datagen plans: Plan-first answers (a short plan in comments above the code), as an overlay.
// gkod-datagen steps: the flat sketch of each part (the first step of a step-by-step create), as an overlay.
// gkod-datagen tree-code, edit-code, code-tree: code from a structure and size values, a part's code after an edit, and
//   the part behind a piece of code (the classic-ML model's writers), JSON lines in and out.
import { main } from '../src/cli.ts';

const argv = process.argv.slice(2);
if (argv[0] === 'edits') {
  const { main: edits } = await import('../src/edits/cli.ts');
  process.exit(await edits(argv.slice(1)));
}
if (argv[0] === 'sets') {
  const { main: sets } = await import('../src/splits/cli.ts');
  process.exit(await sets(argv.slice(1)));
}
if (argv[0] === 'wording') {
  const { main: wording } = await import('../src/wording.ts');
  process.exit(await wording(argv.slice(1)));
}
if (argv[0] === 'plans') {
  const { main: plans } = await import('../src/plans.ts');
  process.exit(await plans(argv.slice(1)));
}
if (argv[0] === 'steps') {
  const { main: steps } = await import('../src/steps.ts');
  process.exit(await steps(argv.slice(1)));
}
if (argv[0] === 'tree-code' || argv[0] === 'edit-code' || argv[0] === 'code-tree') {
  const { main: treeCode } = await import('../src/treecode.ts');
  process.exit(await treeCode(argv[0]));
}
process.exit(await main(argv));
