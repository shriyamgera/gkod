import type { PartJoint, PartsSummary } from './api';

// How a parts job's pieces go back together, in plain words, from the engine's summary of its pieces and joints.

/** "part1-bottom" reads "Part 1 (bottom)", "loose2" "Loose piece 2", "dowel3" "Dowel 3". */
export function pieceLabel(name: string): string {
  const part = /^part(\d+)-(bottom|middle|top)(?:-([a-j]))?$/.exec(name);
  if (part) return `Part ${part[1]} (${part[2]}${part[3] ? `, piece ${part[3]}` : ''})`;
  const loose = /^loose(\d+)$/.exec(name);
  if (loose) return `Loose piece ${loose[1]}`;
  const dowel = /^dowel(\d+)$/.exec(name);
  if (dowel) return `Dowel ${dowel[1]}`;
  return name;
}

/** "A", "A and B", "A, B and C" */
export function listOf(words: string[]): string {
  if (words.length <= 1) return words[0] ?? '';
  return `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`;
}

const mm = (value: number | null) => (value === null ? '' : `${value % 1 === 0 ? value.toFixed(0) : value.toFixed(1)} mm `);

export type GuideStep = { text: string; cut: number | null };

type Group = { joint: PartJoint; count: number };

/** One step per joint (pegs, dowels or glue on the same cut between the same pieces count as one), bottom cut first,
 * then the loose pieces that are glued back on. */
export function assemblyGuide(summary: PartsSummary): GuideStep[] {
  const groups = new Map<string, Group>();
  for (const joint of summary.joints) {
    const key = [joint.cut, joint.kind, [...joint.pieces].sort().join('+'), joint.kind === 'peg' ? joint.carrier : ''].join('|');
    const group = groups.get(key);
    if (group) group.count += 1;
    else groups.set(key, { joint, count: 1 });
  }
  const ordered = [...groups.values()].sort((a, b) => (a.joint.cut ?? 99) - (b.joint.cut ?? 99));
  const steps: GuideStep[] = ordered.map(({ joint, count }) => ({ text: jointText(joint, count), cut: joint.cut }));
  for (const piece of summary.pieces.filter((item) => item.kind === 'loose')) {
    steps.push({ text: `Glue ${pieceLabel(piece.name)} back where it met the figure.`, cut: null });
  }
  return steps;
}

function jointText(joint: PartJoint, count: number): string {
  const labels = joint.pieces.map(pieceLabel);
  const where = joint.cut === null ? '' : ` at cut ${joint.cut}`;
  if (joint.kind === 'peg') {
    const other = joint.pieces.filter((name) => name !== joint.carrier).map(pieceLabel);
    const pegs = count > 1 ? `the ${count} ${mm(joint.pegMm)}pegs` : `the ${mm(joint.pegMm)}peg`;
    const sockets = count > 1 ? 'their sockets' : 'its socket';
    const key = joint.key ? ', the small key beside it lined up with its slot' : '';
    if (!joint.carrier || other.length === 0) return `Join ${listOf(labels)} with ${pegs}${where}${key}.`;
    return `Push ${pegs} on ${pieceLabel(joint.carrier)} into ${sockets} in ${listOf(other)}${where}${key}.`;
  }
  if (joint.kind === 'dowels') {
    const n = joint.count ?? 2;
    const dowels = `${n} ${mm(joint.dowelMm)}dowel${n === 1 ? '' : 's'}`;
    return labels.length >= 2
      ? `Glue ${dowels} into the holes in ${labels[0]}, then press ${listOf(labels.slice(1))} onto them${where}.`
      : `Join the pieces with ${dowels}${where}: glue them into the holes on both sides.`;
  }
  return labels.length >= 2 ? `Glue ${listOf(labels)} together${where}.` : `Glue the pieces together${where}.`;
}

/** The pieces GKod's own check on the plate or the engine found still sagging, by label. */
export function saggingPieces(summary: PartsSummary | null): string[] {
  if (!summary) return [];
  const named = summary.stillSagging.map((item) => item.name);
  const failing = summary.pieces.filter((piece) => !piece.passes && piece.kind !== null).map((piece) => piece.name);
  return [...new Set([...named, ...failing])].map(pieceLabel);
}
