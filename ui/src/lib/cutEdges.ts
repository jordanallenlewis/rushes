// A dragged cut edge (#602) and what it will do, before Apply. The cut keeps or drops whole sentences and fits its own
// edges around them, so `rushes feedback apply` (feedback._edges) turns a `cut:` change's `edges` into sentence keeps
// and cuts: a sentence (or a cut filler) whose middle the new edge passes comes back; a sentence of the piece whose
// middle it leaves out goes. This file mirrors that rule so the studio can say what a drag does, refuse a drag that
// would do nothing, and stop an edge at the neighbouring piece or the source's ends. Take seconds throughout.
import type { CutEntry, RemovedEntry, ReviewPack } from './types';

export interface EdgeDrag {
  /** The change's `edges` field: the piece's new start and/or end (take seconds, clamped). */
  edges: { src0?: number; src1?: number };
  back: RemovedEntry[];
  gone: number[];
  trims: string[];
  /** Why the edge stopped short of where it was dragged, in plain words; null when it did not. */
  clamped: string | null;
  label: string;
}

const r3 = (v: number) => Math.round(v * 1000) / 1000;
const mid = (a: number, b: number) => (a + b) / 2;

/** How far the piece's edges can go: the end of the piece before it and the start of the piece after it on the same rush. */
export function pieceRoom(pack: ReviewPack, piece: CutEntry): { lo: number; hi: number; before?: CutEntry; after?: CutEntry } {
  let lo = 0;
  let hi = pack.source_duration || piece.src1;
  let before: CutEntry | undefined;
  let after: CutEntry | undefined;
  for (const c of pack.cuts) {
    if (c.id === piece.id || c.rush !== piece.rush) continue;
    if (c.src1 <= piece.src0 + 1e-6 && c.src1 >= lo) [lo, before] = [c.src1, c];
    else if (c.src0 >= piece.src1 - 1e-6 && c.src0 <= hi) [hi, after] = [c.src0, c];
  }
  return { lo, hi, before, after };
}

/** Where `edge` of `piece` lands when dragged to take time `t`, and what that does; null when it would change nothing. */
export function dragEdge(pack: ReviewPack, piece: CutEntry, edge: 'in' | 'out', t: number): EdgeDrag | null {
  const { lo, hi, before, after } = pieceRoom(pack, piece);
  const outN = (c: CutEntry) => [...pack.cuts].sort((a, b) => a.out0 - b.out0).indexOf(c) + 1;
  let clamped: string | null = null;
  let n0 = piece.src0;
  let n1 = piece.src1;
  if (edge === 'in') {
    n0 = Math.min(t, piece.src1 - 0.04);
    if (n0 < lo) {
      n0 = lo;
      clamped = before ? `stopped at the end of piece ${outN(before)}` : 'stopped at the start of the recording';
    }
  } else {
    n1 = Math.max(t, piece.src0 + 0.04);
    if (n1 > hi) {
      n1 = hi;
      clamped = after ? `stopped at the start of piece ${outN(after)}` : 'stopped at the end of the recording';
    }
  }
  const comesBack = (m: number) => !(piece.src0 <= m && m <= piece.src1) && lo <= m && m <= hi && n0 <= m && m <= n1;
  const back = pack.removed.filter((r) => comesBack(mid(r.src0, r.src1)));
  const gone = (piece.sentences ?? []).filter((s) => !(n0 <= mid(s.src0, s.src1) && mid(s.src0, s.src1) <= n1)).map((s) => s.sid);
  const trims = (pack.trims ?? []).filter((x) => x.action === 'cut' && x.ref && x.cut0 != null && x.cut1 != null && comesBack(mid(x.cut0, x.cut1))).map((x) => x.ref as string);
  if (!back.length && !gone.length && !trims.length) return null;
  const moved = edge === 'in' ? n0 - piece.src0 : n1 - piece.src1;
  const what = [
    back.length === 1 ? `brings back “${back[0].text}”` : back.length ? `brings back ${back.length} sentences` : '',
    gone.length ? `leaves out ${gone.length} sentence${gone.length > 1 ? 's' : ''}` : '',
    trims.length ? `keeps ${trims.length} filler${trims.length > 1 ? 's' : ''}` : '',
  ].filter(Boolean);
  const label =
    `Piece ${outN(piece)} ${edge === 'in' ? 'starts' : 'ends'} ${Math.abs(moved).toFixed(2)} s ${moved < 0 ? 'earlier' : 'later'}: ${what.join(', ')}` +
    (clamped ? ` (${clamped})` : '');
  return { edges: edge === 'in' ? { src0: r3(n0) } : { src1: r3(n1) }, back, gone, trims, clamped, label };
}
