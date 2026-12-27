// The take in source time (#459): the kept pieces where they lie in the recording, and every gap between them (a
// removed pause, retake, filler or aside) as a block with its reason. Each block also has its place in edit time,
// where a gap has no length (it closes at the join), so a strip can animate from one layout to the other.
import { cutKind, plainReasons } from './decisionText';
import type { CutEntry, EdlPiece, KeptWords, RemovedEntry, TrimEntry } from './types';

export interface SourceBlock {
  kind: 'kept' | 'gone';
  src0: number;
  src1: number;
  /** Edit time: a gone block's out0 and out1 are the join it closes into. */
  out0: number;
  out1: number;
  /** Why a gone block is out (the strongest of its reasons); null for a kept one. */
  reason: string | null;
  why?: string;
  said?: string;
  kept?: KeptWords;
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
export function sourceLayout(pieces: EdlPiece[], removed: RemovedEntry[], trims: TrimEntry[], sourceDuration: number, cuts: CutEntry[] = []): SourceLayout | null {
  if (!pieces.length || new Set(pieces.map((p) => p.rush)).size > 1) return null;
  if (pieces.some((p, i) => i > 0 && p.src0 < pieces[i - 1].src1 - 1e-6)) return null;
  const duration = Math.max(sourceDuration, pieces[pieces.length - 1].src1);
  const blocks: SourceBlock[] = [];
  const gap = (src0: number, src1: number, at: number, recorded?: string) => {
    if (src1 - src0 < MIN_GAP) return;
    const inside = (a: number, b: number) => (a + b) / 2 >= src0 - 1e-6 && (a + b) / 2 <= src1 + 1e-6;
    const sentences = removed.filter((r) => inside(r.src0, r.src1));
    const cut = trims.filter((t) => t.action === 'cut' && inside(t.cut0 ?? t.src0, t.cut1 ?? t.src1));
    const reasons = [...sentences.flatMap(r => r.reasons.length ? r.reasons : ['unknown']), ...cut.map(t => t.reason)];
    const reason = reasons.length ? cutKind(reasons) : 'pause';
    const why = plainReasons([reason], recorded);
    const match = sentences.find(r => plainReasons(r.reasons) === why) ?? cut.find(t => plainReasons([t.reason]) === why);
    const said = match?.text.trim();
    const label = `${why}, ${(src1 - src0).toFixed(1)} s${said ? `: “${quote(said)}”` : ''}`;
    blocks.push({ kind: 'gone', src0, src1, out0: at, out1: at, reason, why, said, kept: match?.kept, label });
  };
  let src = 0;
  let out = 0;
  for (const [i, p] of pieces.entries()) {
    gap(src, p.src0, out, cuts[i]?.why_before);
    blocks.push({ kind: 'kept', src0: p.src0, src1: p.src1, out0: p.out0, out1: p.out1, reason: null, label: `kept, ${(p.src1 - p.src0).toFixed(1)} s` });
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
