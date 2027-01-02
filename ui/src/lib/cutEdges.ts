// A dragged cut edge (#602) and what it will do, before Apply. The cut keeps or drops whole sentences and fits its own
// edges around them, so `rushes feedback apply` (feedback.edge_effect) turns a `cut:` change's `edges` into sentence
// keeps and cuts. This file mirrors that rule so the studio can say what a drag does, refuse a drag that would do
// nothing (or leave out every sentence), and stop an edge at the neighbouring piece or the source's ends. Both copies
// run the same cases: tests/fixtures/cut_edges.json. Take seconds throughout.
//
// The rule: a removed sentence or a cut filler outside the piece whose middle the new edges take in comes back; a
// sentence of the piece whose part inside the piece has its middle outside the new edges goes (a sentence split over
// two pieces is judged on this piece's part only); a filler kept by a veto inside the piece that the new edges leave
// out loses its veto. An edge dragged out into a wait, past no removed sentence or filler, brings that wait in
// (`longer`), up to the sentence or filler it reaches. An edge that did not move changes nothing. A piece without words has no sentences to go by: its
// edges go where they are dragged, and `longer` / `shorter` are the stretches of the recording that come in and go out.
import type { CutEntry, EdlPiece, RemovedEntry, ReviewPack } from './types';

/** Timeline indices are only meaningful for the same ordered pieces as the review pack. */
export function alignedCuts(pack: ReviewPack | null, pieces: EdlPiece[]): CutEntry[] | null {
  if (!pack || !pieces.length || pack.cuts.length !== pieces.length) return null;
  const cuts = pack.cuts.slice().sort((a, b) => a.out0 - b.out0);
  const same = (a: number, b: number) => Math.abs(a - b) <= 1e-6;
  return pieces.every((p, i) => {
    const c = cuts[i];
    const original = pack.edl_sids?.[c.id] ?? c.sids;
    return c.rush === (p.rush === 'primary' ? 'main' : p.rush ?? 'main')
      && same(c.src0, p.src0) && same(c.src1, p.src1) && same(c.out0, p.out0) && same(c.out1, p.out1)
      && c.f0 === p.f0 && c.f1 === p.f1
      && original.length === (p.sids?.length ?? 0) && original.every((sid, j) => sid === p.sids?.[j]);
  }) ? cuts : null;
}

type Edges = { src0?: number; src1?: number };

export interface EdgeDrag {
  /** The change's `edges` field: the piece's new start and/or end (take seconds, clamped), merged with an earlier drag. */
  edges: Edges;
  back: RemovedEntry[];
  gone: number[];
  /** Cut fillers it keeps (edits.json keep_trims). */
  trims: string[];
  /** Fillers kept by a veto that it lets go (out of keep_trims). */
  dropTrims: string[];
  /** A piece without words: the stretches (take seconds) that come in and that go out. */
  longer: [number, number][];
  shorter: [number, number][];
  /** Why the edge stopped short of where it was dragged, in plain words; null when it did not. */
  clamped: string | null;
  /** Why the drag is refused: it changes nothing, or it would leave out every sentence of the piece. */
  refuse: null | 'nothing' | 'every';
  label: string;
}

const r3 = (v: number) => Math.round(v * 1000) / 1000;
const mid = (a: number, b: number) => (a + b) / 2;
const EPS = 1e-6;
const SHORTEST_S = 0.12; // a shorter piece plays as a stutter (rushes.cut_spans)

/** How far the piece's edges can go: the end of the piece before it and the start of the piece after it on the same rush. */
export function pieceRoom(pack: ReviewPack, piece: CutEntry): { lo: number; hi: number; before?: CutEntry; after?: CutEntry } {
  let lo = 0;
  let hi = pack.source_duration || piece.src1;
  let before: CutEntry | undefined;
  let after: CutEntry | undefined;
  for (const c of pack.cuts) {
    if (c.id === piece.id || c.rush !== piece.rush || c.cold_open) continue; // a cold open's copy is no neighbour
    if (c.src1 <= piece.src0 + EPS && c.src1 >= lo) [lo, before] = [c.src1, c];
    else if (c.src0 >= piece.src1 - EPS && c.src0 <= hi) [hi, after] = [c.src0, c];
  }
  return { lo, hi, before, after };
}

/** What `edges` (already clamped to the room) do to `piece`: the mirror of feedback.edge_effect. */
export function edgeEffect(pack: ReviewPack, piece: CutEntry, n0: number, n1: number): Pick<EdgeDrag, 'back' | 'gone' | 'trims' | 'dropTrims' | 'longer' | 'shorter' | 'refuse'> {
  const { lo, hi } = pieceRoom(pack, piece);
  const [a0, a1] = [piece.src0, piece.src1];
  const none = { back: [], gone: [], trims: [], dropTrims: [], longer: [], shorter: [] };
  if (piece.cold_open) return { ...none, refuse: 'nothing' };
  if (Math.abs(n0 - a0) <= EPS && Math.abs(n1 - a1) <= EPS) return { ...none, refuse: 'nothing' };
  if (!piece.sids?.length) {
    const spans = (list: [number, number][]) => list.filter(([x, y]) => y - x > EPS);
    return { ...none, longer: spans([[n0, a0], [a1, n1]]), shorter: spans([[a0, n0], [n1, a1]]), refuse: null };
  }
  const comesBack = (m: number) => !(a0 <= m && m <= a1) && lo <= m && m <= hi && n0 <= m && m <= n1;
  const leftOut = (m: number) => a0 <= m && m <= a1 && !(n0 <= m && m <= n1);
  const parts: [number, number][] = [];
  for (const s of piece.sentences ?? []) {
    const [p0, p1] = [Math.max(s.src0, a0), Math.min(s.src1, a1)];
    if (p1 > p0) parts.push([s.sid, mid(p0, p1)]);
  }
  const back = pack.removed.filter((r) => r.sid != null && comesBack(mid(r.src0, r.src1)));
  const gone = [...new Set(parts.filter(([, m]) => leftOut(m)).map(([sid]) => sid))].sort((a, b) => a - b);
  const trims: string[] = [];
  const dropTrims: string[] = [];
  for (const x of pack.trims ?? []) {
    if (!x.ref) continue;
    if (x.action === 'cut' && x.cut0 != null && x.cut1 != null && comesBack(mid(x.cut0, x.cut1))) trims.push(x.ref);
    else if (x.action === 'keep' && x.why === 'veto' && leftOut(mid(x.src0, x.src1))) dropTrims.push(x.ref);
  }
  const cutTrims = (pack.trims ?? []).flatMap((x) => (x.cut0 != null && x.cut1 != null ? [{ ref: x.ref, src0: x.cut0, src1: x.cut1 }] : []));
  const said = [...back, ...cutTrims.filter((x) => x.ref && trims.includes(x.ref))].map((r) => mid(r.src0, r.src1));
  const shut = [...pack.removed.filter((r) => r.sid != null), ...cutTrims];
  const longer: [number, number][] = [];
  for (const [start, end] of [[n0, a0], [a1, n1]]) { // the wait an edge is dragged out into
    let [x, y] = [start, end];
    if (y <= x || said.some((m) => x <= m && m <= y)) continue;
    for (const s of shut) {
      if (s.src1 <= x || s.src0 >= y) continue;
      if (start < a0) x = Math.min(y, Math.max(x, s.src1));
      else y = Math.max(x, Math.min(y, s.src0));
    }
    if (y - x >= SHORTEST_S - EPS) longer.push([x, y]);
  }
  const all = new Set(parts.map(([sid]) => sid));
  const refuse = parts.length && gone.length === all.size ? 'every' : !back.length && !gone.length && !trims.length && !dropTrims.length && !longer.length ? 'nothing' : null;
  return { back, gone, trims: [...new Set(trims)].sort(), dropTrims: [...new Set(dropTrims)].sort(), longer: refuse === 'every' ? [] : longer, shorter: [], refuse };
}

/** One dragged edge that waits to be applied: piece `i`'s start or end, from where it is to where it was dragged (edit
 * time, as the timeline shows the piece now). */
export interface ProposedEdge {
  i: number;
  edge: 'in' | 'out';
  from: number;
  to: number;
}

/** The dragged edges among the proposed changes, for the timeline. They come from the changes alone, so an undo, an
 * Apply or a reload shows what is still proposed and nothing else. */
export function proposedEdges(cuts: CutEntry[] | null, changes: { id: string; fb?: { edges?: Edges } }[]): ProposedEdge[] {
  return (cuts ?? []).flatMap((c, i) => {
    const e = changes.find((x) => x.id === c.id)?.fb?.edges;
    const out: ProposedEdge[] = [];
    if (e?.src0 != null && Math.abs(e.src0 - c.src0) > EPS) out.push({ i, edge: 'in', from: c.out0, to: c.out0 + e.src0 - c.src0 });
    if (e?.src1 != null && Math.abs(e.src1 - c.src1) > EPS) out.push({ i, edge: 'out', from: c.out1, to: c.out1 + e.src1 - c.src1 });
    return out;
  });
}

/** Where `edge` of `piece` lands when dragged to take time `t` (on top of an earlier drag's `pending` edges), and what
 * the whole change then does. */
export function dragEdge(pack: ReviewPack, piece: CutEntry, edge: 'in' | 'out', t: number, pending: Edges = {}): EdgeDrag {
  const { lo, hi, before, after } = pieceRoom(pack, piece);
  const outN = (c: CutEntry) => [...pack.cuts].sort((a, b) => a.out0 - b.out0).indexOf(c) + 1;
  let clamped: string | null = null;
  // the other edge is where an earlier drag left it, so an in-drag after an out-drag never crosses it
  let n0 = pending.src0 ?? piece.src0;
  let n1 = pending.src1 ?? piece.src1;
  if (edge === 'in') {
    n0 = Math.min(t, n1 - 0.04);
    if (n0 < lo) {
      n0 = lo;
      clamped = before ? `stopped at the end of piece ${outN(before)}` : 'stopped at the start of the recording';
    }
  } else {
    n1 = Math.max(t, n0 + 0.04);
    if (n1 > hi) {
      n1 = hi;
      clamped = after ? `stopped at the start of piece ${outN(after)}` : 'stopped at the end of the recording';
    }
  }
  const fx = edgeEffect(pack, piece, n0, n1);
  const edges: Edges = { ...pending, ...(edge === 'in' ? { src0: r3(n0) } : { src1: r3(n1) }) };
  const moved = edge === 'in' ? n0 - piece.src0 : n1 - piece.src1;
  const secs = (list: [number, number][]) => list.reduce((n, [x, y]) => n + y - x, 0).toFixed(1);
  const what = [
    fx.longer.length ? `brings in ${secs(fx.longer)} s` : '',
    fx.shorter.length ? `leaves out ${secs(fx.shorter)} s` : '',
    fx.back.length === 1 ? `brings back “${fx.back[0].text}”` : fx.back.length ? `brings back ${fx.back.length} sentences` : '',
    fx.gone.length ? `leaves out ${fx.gone.length} sentence${fx.gone.length > 1 ? 's' : ''}` : '',
    fx.trims.length ? `keeps ${fx.trims.length} filler${fx.trims.length > 1 ? 's' : ''}` : '',
    fx.dropTrims.length ? `cuts ${fx.dropTrims.length} kept filler${fx.dropTrims.length > 1 ? 's' : ''} again` : '',
  ].filter(Boolean);
  const label =
    `Piece ${outN(piece)} ${edge === 'in' ? 'starts' : 'ends'} ${Math.abs(moved).toFixed(2)} s ${moved < 0 ? 'earlier' : 'later'}: ${what.join(', ')}` +
    (fx.back.some((r) => r.reasons?.includes('retake')) ? ' (said again later; listen for a repeat)' : '') +
    (clamped ? ` (${clamped})` : '');
  return { edges, ...fx, clamped, label };
}
