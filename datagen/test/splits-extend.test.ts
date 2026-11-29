import { describe, expect, it } from 'vitest';
import { forbiddenPairs, pairsIn } from '../src/splits/design.ts';
import { keysOf, needsOf, pickExtension, readHashLines, replayProblems, type Replay } from '../src/splits/extend.ts';
import { Ledger } from '../src/splits/rules.ts';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

const generator = { name: 'gkod-datagen', version: '0.1.0', commit: '0'.repeat(40), dirty: false } as const;

describe('sets extend', () => {
  it('takes only parts with a short (family, feature), within the training rules, and stops when nothing is short', () => {
    const needs = new Map([['plate|lip', 3], ['tray|tabs', 2]]);
    const plan = pickExtension({ seed: 9105, needs, ledger: new Ledger(), generator, limit: 400_000 });
    expect(plan.short).toEqual({});
    const lips = plan.parts.filter((p) => keysOf(p.row!).includes('plate|lip')).length;
    const tabs = plan.parts.filter((p) => keysOf(p.row!).includes('tray|tabs')).length;
    expect(lips).toBeGreaterThanOrEqual(3);
    expect(tabs).toBeGreaterThanOrEqual(2);
    for (const part of plan.parts) {
      expect(keysOf(part.row!).some((key) => needs.has(key))).toBe(true);
      expect(pairsIn(part.row!.tree, forbiddenPairs('train'))).toEqual([]);
    }
  });

  it('picks the same parts every time', () => {
    const run = () => pickExtension({ seed: 9105, needs: new Map([['knob|flat', 2]]), ledger: new Ledger(), generator, limit: 400_000 }).parts.map((p) => p.row!.tree_sha256);
    expect(run()).toEqual(run());
  });

  it('never takes a tree another split holds, or a near-copy of one', () => {
    const first = pickExtension({ seed: 9105, needs: new Map([['plate|lip', 2]]), ledger: new Ledger(), generator, limit: 400_000 });
    const ledger = new Ledger();
    for (const part of first.parts) ledger.add('dev', part.row!.tree, part.row!.tree_sha256);
    const again = pickExtension({ seed: 9105, needs: new Map([['plate|lip', 2]]), ledger, generator, limit: 400_000 });
    const devTrees = new Set(first.parts.map((p) => p.row!.tree_sha256));
    expect(again.parts.some((p) => devTrees.has(p.row!.tree_sha256))).toBe(false);
  });

  it('reports what is still short at the index limit', () => {
    const plan = pickExtension({ seed: 9105, needs: new Map([['plate|lip', 50]]), ledger: new Ledger(), generator, limit: 50 });
    expect(plan.tried).toBe(50);
    expect(plan.short['plate|lip']).toBeGreaterThan(0);
  });

  it('counts each (family, feature) of the training parts and what each needs', () => {
    const plan = pickExtension({ seed: 9105, needs: new Map([['plate|lip', 2]]), ledger: new Ledger(), generator, limit: 400_000 });
    const rows = plan.parts.map((p) => p.row!);
    const { before, needs } = needsOf(rows, 5);
    expect(before['plate|lip']).toBe(rows.filter((r) => keysOf(r).includes('plate|lip')).length);
    expect(needs.get('plate|lip')).toBe(5 - before['plate|lip']!);
  });

  it('refuses a replay that differs from the manifest', () => {
    const replay = { trees: { train: new Set(['a']), dev: new Set(['b']), test: new Set(['c']) } } as unknown as Replay;
    const manifest = { trees: { train: { unique: 1, sha256: 'x' }, dev: { unique: 1, sha256: 'y' }, test: { unique: 2, sha256: 'z' } } };
    expect(replayProblems(replay, manifest)).toHaveLength(3);
  });

  it('reads the committed hash lines', () => {
    const dir = mkdtempSync(join(tmpdir(), 'ext-'));
    const file = join(dir, 'h.sha256');
    writeFileSync(file, `${'a'.repeat(64)}  train/create.jsonl\n${'b'.repeat(64)}  manifest.json\n`);
    expect(readHashLines(file)).toEqual({ 'train/create.jsonl': 'a'.repeat(64), 'manifest.json': 'b'.repeat(64) });
  });
});
