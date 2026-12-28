// The take in source time (#459): the kept pieces where they lie in the recording, and every gap between them (a
// removed pause, retake, filler or aside) as a block with its reason. Each block also has its place in edit time,
// where a gap has no length (it closes at the join), so a strip can animate from one layout to the other.
import type { EdlPiece, Gap, Stays } from './types';

export interface SourceBlock {
  kind: 'kept' | 'gone';
  src0: number;
  src1: number;
  /** Edit time: a gone block's out0 and out1 are the join it closes into. */
  out0: number;
  out1: number;
  /** Why a gone block is out, in the sentence every place shows (the review pack's `gaps`); null for a kept one. */
  says: string | null;
  stays?: Stays;
  label: string;
}
export interface SourceLayout {
  duration: number;
  runtime: number;
  blocks: SourceBlock[];
}

const MIN_GAP = 0.02; // s: pieces closer than this in the take are one stretch
const quote = (s: string) => (s.length > 40 ? `${s.slice(0, 39)}…` : s);

/** The layout, or null when it cannot be drawn on one line: no pieces, several recordings, or pieces out of take
 * order (a cold open plays a line from later in the take first). */
export function sourceLayout(pieces: EdlPiece[], gaps: Gap[], sourceDuration: number): SourceLayout | null {
  if (!pieces.length || new Set(pieces.map((p) => p.rush)).size > 1) return null;
  if (pieces.some((p, i) => i > 0 && p.src0 < pieces[i - 1].src1 - 1e-6)) return null;
  const duration = Math.max(sourceDuration, pieces[pieces.length - 1].src1);
  const blocks: SourceBlock[] = [];
  const gap = (src0: number, src1: number, at: number) => {
    if (src1 - src0 < MIN_GAP) return;
    const over = (g: Gap) => Math.min(g.src1, src1) - Math.max(g.src0, src0);
    const why = gaps.filter((g) => over(g) > 0).sort((a, b) => over(b) - over(a))[0];
    const label = `${why?.says ?? 'Not in the video'}, ${(src1 - src0).toFixed(1)} s${why?.stays ? `. What stays: “${quote(why.stays.text)}”` : ''}`;
    blocks.push({ kind: 'gone', src0, src1, out0: at, out1: at, says: why?.says ?? null, ...(why?.stays ? { stays: why.stays } : {}), label });
  };
  let src = 0;
  let out = 0;
  for (const p of pieces) {
    gap(src, p.src0, out);
    blocks.push({ kind: 'kept', src0: p.src0, src1: p.src1, out0: p.out0, out1: p.out1, says: null, label: `kept, ${(p.src1 - p.src0).toFixed(1)} s` });
    src = p.src1;
    out = p.out1;
  }
  gap(src, duration, out);
  return { duration, runtime: out, blocks };
}

/** Edit time of a take time; a time in a removed span is its join. */
export function sourceToEdit(L: SourceLayout, s: number): number {
  const b = L.blocks.find((x) => s >= x.src0 && s <= x.src1) ?? L.blocks[L.blocks.length - 1];
  return b.kind === 'kept' ? b.out0 + Math.min(s, b.src1) - b.src0 : b.out0;
}

/** Take time of an edit time. */
export function editToSource(L: SourceLayout, t: number): number {
  const kept = L.blocks.filter((b) => b.kind === 'kept');
  const b = kept.find((x) => t >= x.out0 && t < x.out1) ?? kept[kept.length - 1];
  return b.src0 + Math.min(Math.max(t, b.out0), b.out1) - b.out0;
}
