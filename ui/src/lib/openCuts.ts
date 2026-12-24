// The timeline while a dragged cut edge waits for Apply (#602): what comes back of the recording has no place in the
// edit as it is, so the lane opens at the cut and everything after it moves over. "Edit time" is the time in the video
// as it is; "view time" is where that moment is drawn, with the openings counted in. Display only: what a drag
// proposes is worked out in edit time (lib/cutEdges.ts) and never read from here.
import type { ProposedEdge } from './cutEdges';
import type { EdlPiece, Peaks } from './types';

/** A dragged edge: how much longer (above 0) or shorter (below 0) it makes piece `i`, in seconds. */
export interface Move {
  i: number;
  edge: 'in' | 'out';
  by: number;
}
/** Where a dragged edge opens the lane: at edit time `at`, `len` seconds wide (0 when the piece gets shorter), with
 * `before` seconds of earlier openings in front of it. */
export interface Opening extends Move {
  at: number;
  len: number;
  before: number;
}

const EPS = 1e-6;
const join = (p: EdlPiece, edge: 'in' | 'out') => (edge === 'in' ? p.out0 : p.out1);

export const movesOf = (proposed: ProposedEdge[]): Move[] => proposed.map((p) => ({ i: p.i, edge: p.edge, by: p.edge === 'in' ? p.from - p.to : p.to - p.from }));

/** The openings in the order they are drawn: at one join the end of the piece before comes first. */
export function openings(moves: Move[], pieces: EdlPiece[]): Opening[] {
  let before = 0;
  return moves
    .filter((m) => pieces[m.i])
    .map((m) => ({ ...m, at: join(pieces[m.i], m.edge), len: Math.max(0, m.by), before: 0 }))
    .sort((a, b) => (Math.abs(a.at - b.at) > EPS ? a.at - b.at : a.i - b.i || (a.edge === 'in' ? -1 : 1)))
    .map((o) => {
      const placed = { ...o, before };
      before += o.len;
      return placed;
    });
}

/** View time of a moment of the video. The moment of a join is the first one after it, so it lies after the opening. */
export function toView(list: Opening[], t: number, dur: number): number {
  let v = t;
  for (const o of list) if (t >= o.at - EPS && o.at < dur - EPS) v += o.len;
  return v;
}

/** The moment of the video at a view time; inside an opening there is none yet, so it is the join. */
export function toEdit(list: Opening[], v: number): number {
  for (const o of list) {
    if (v < o.at + o.before) return v - o.before;
    if (v <= o.at + o.before + o.len) return o.at;
  }
  const last = list[list.length - 1];
  return last ? v - last.before - last.len : v;
}

/** View time of a piece's edge, where its handle sits: at the far side of what it brings in, or inside its own piece
 * when it leaves something out. An edge that was not dragged keeps to its own piece's side of the join. */
export function edgeAt(list: Opening[], pieces: EdlPiece[], i: number, edge: 'in' | 'out'): number {
  const o = list.find((x) => x.i === i && x.edge === edge);
  if (o) return o.at + o.before + (edge === 'in' ? Math.max(0, -o.by) : o.by);
  const at = join(pieces[i], edge);
  return at + list.reduce((n, x) => (x.at < at - EPS || (edge === 'in' && x.at <= at + EPS && x.i < i) ? n + x.len : n), 0);
}

/** The way from one set of moves to another, for the short settling after a drag, an undo or a dropped change. */
export function between(from: Move[], to: Move[], k: number): Move[] {
  const id = (m: Move) => `${m.i}${m.edge}`;
  const a = new Map(from.map((m) => [id(m), m.by]));
  const b = new Map(to.map((m) => [id(m), m.by]));
  return [...to, ...from.filter((m) => !b.has(id(m)))].map((m) => {
    const [x, y] = [a.get(id(m)) ?? 0, b.get(id(m)) ?? 0];
    return { ...m, by: x + (y - x) * k };
  });
}

type Pair = [number, number];
export const loudest = (list: Pair[]): number => list.reduce((m, [lo, hi]) => Math.max(m, Math.abs(lo), Math.abs(hi)), 0) || 1;

/** The bars of `list` (evenly spread over `secs` seconds) between `t0` and `t1`, as one SVG path in a box 1000 wide for
 * `from`..`from + width` seconds and 100 high; `top` is the level that fills it. */
export function bars(list: Pair[], secs: number, t0: number, t1: number, from: number, width: number, top: number): string {
  if (!list.length || !(secs > 0) || !(width > 0)) return '';
  const n = list.length;
  let d = '';
  for (let i = Math.max(0, Math.ceil((t0 / secs) * n - 0.5)); i < n; i++) {
    const t = ((i + 0.5) / n) * secs;
    if (t >= t1) break;
    const y = (v: number) => 50 - Math.min(1, Math.max(-1, v / top)) * 46;
    const [y0, y1] = [y(list[i][1]), y(list[i][0])];
    d += `M${(((t - from) / width) * 1000).toFixed(1)} ${y0.toFixed(1)}V${Math.max(y1, y0 + 0.6).toFixed(1)}`;
  }
  return d;
}

/** The level in the recording that is drawn as high as `top` in the edit: the mix is louder or quieter than the
 * recording, and a stretch that comes back must look as loud as its neighbours. The median over the kept pieces. */
export function sourceTop(edit: Peaks, src: Peaks, pieces: EdlPiece[], top: number): number {
  const loud = (p: Peaks, a: number, b: number) => {
    const k = p.peaks.length / p.duration;
    return p.peaks.slice(Math.floor(a * k), Math.ceil(b * k)).reduce((m, [lo, hi]) => Math.max(m, -lo, hi), 0);
  };
  const gains = pieces.flatMap((p) => {
    const [e, s] = [loud(edit, p.out0, p.out1), loud(src, p.src0, p.src1)];
    return e > 0 && s > 0 ? [s / e] : [];
  });
  return gains.length ? top * gains.sort((a, b) => a - b)[gains.length >> 1] : loudest(src.peaks);
}
