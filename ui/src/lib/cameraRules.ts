// Where a camera move goes and how it is framed when a person asks for it: the rules of the moves step
// (src/rushes/picture/moves.py), on the same data. The step writes down the moves as it planned them (`lay` of
// work/moves.json); all that was asked is laid on those, never on where a move ended up, so both arrive at the same frames
// after any number of changes. Pure. Both sides run the cases of tests/fixtures/player_rules.json, which the step writes.
import { even, us6 as r6 } from './captionRules';

/** Output frames [f0, f1): the scale and the centre of the crop from their start to their end (`Seg` of render/camera.py). */
export interface LiveMove {
  f0: number; f1: number; s0: number; s1: number; c0: [number, number]; c1: [number, number]; ease: string;
  /** The move of the review it is part of. */
  of?: string;
  pauses?: { from: number; n: number; join: number }[];
}
type Key = [number, number, number, number]; // frame, scale, x, y
interface Shape { f0: number; f1: number; scale0: number; scale1: number; centre: [number, number][]; ease: string; path?: Key[]; hold_to?: number }
export interface LayMove extends Shape {
  id: string; kind: string; t: number; least?: number; flow?: boolean; close?: boolean; room?: [number, number | null];
  /** One of a screen recording. */
  screen?: boolean;
}
/** A row of `edits.json` moves: `t` and `time` are take times. */
export interface MoveAsk { kind: string; t: number; centre?: [number, number]; scale?: number; time?: number; hold?: number }
export interface CameraLay { moves: LayMove[]; blocked: [number, number][]; asks: MoveAsk[];
  /** The cuts whose small steps are evened out: the frame, whether something hides it, the output times of the piece after it. */
  cuts?: [number, boolean, number, number][];
  /** The smallest scale step a cut keeps, the step of a close-up over what is beside it, the most a slow zoom changes in a second. */
  min_step?: number; close_step?: number; slow?: number;
}
/** A kept piece: its first output frame, its frames, and the take times it plays. */
export interface Piece { at: number; frames: number; src0: number; src1: number }

const TOL = 0.0015; // VETO_TOL
const MAX_RATE = 0.005;
const MIN_STEP = 0.04;
const BOX = ['region-punch-in', 'reaction-punch-in'];
export const sameMove = (a: { kind: string; t: number }, m: { kind: string; t: number }) => a.kind === m.kind && Math.abs(a.t - m.t) < TOL;

export function ease(name: string, x: number): number {
  const u = Math.min(1, Math.max(0, x));
  if (name === 'linear') return u;
  if (name === 'ease-in-out') return 0.5 - 0.5 * Math.cos(Math.PI * u);
  if (name === 'ease-in') return u * u;
  if (name === 'ease-out') return 1 - (1 - u) ** 2;
  return 0; // hold
}
/** Scale and the corner of the crop on frame `f` of one segment. */
function on(m: LiveMove, f: number): [number, number, number, number] {
  // Restored frames hold the join without using up any of the move's easing curve.
  const frame = m.pauses?.find((p) => p.from <= f && f < p.from + p.n)?.join ?? f;
  let elapsed = frame - m.f0, length = m.f1 - m.f0;
  for (const p of m.pauses ?? []) {
    if (frame >= p.from + p.n) elapsed -= p.n;
    length -= p.n;
  }
  const e = ease(m.ease, elapsed / Math.max(1, length - 1));
  const s = m.s0 + (m.s1 - m.s0) * e;
  const d = 1 / m.s0 - 1 / m.s1;
  const v = Math.abs(d) < 1e-12 ? e : (1 / m.s0 - 1 / s) / d;
  const w = 1 / Math.max(1, s);
  const at = (a: number, b: number) => Math.min(1 - w, Math.max(0, a + (b - a) * v - w / 2));
  return [s, at(m.c0[0], m.c1[0]), at(m.c0[1], m.c1[1]), w];
}
/** The part of the recording's picture that frame `f` shows: [x, y, size], shares of its width and height. */
export function moveAt(moves: LiveMove[], f: number): [number, number, number] {
  const m = moves.filter((x) => x.f0 <= f && f < x.f1).at(-1);
  return m ? (on(m, f).slice(1) as [number, number, number]) : [0, 0, 1];
}
export function scaleAt(moves: LiveMove[], f: number): number {
  const m = moves.filter((x) => x.f0 <= f && f < x.f1).at(-1);
  return m ? on(m, f)[0] : 1;
}

/** `move_segments` of render/camera.py for one move. */
export function segmentsOf(m: Shape & { id?: string }): LiveMove[] {
  const of = m.id ? { of: m.id } : {};
  if (m.path) {
    const same = (a: Key, b: Key) => a[1] === b[1] && a[2] === b[2] && a[3] === b[3];
    const all = [...m.path].sort((a, b) => a[0] - b[0]);
    const pts = all.filter((q, i) => i === 0 || i === all.length - 1 || !(same(q, all[i - 1]) && same(q, all[i + 1])));
    return pts.slice(1).map((b, i) => ({ f0: pts[i][0], f1: b[0] + 1, s0: pts[i][1], s1: b[1], c0: [pts[i][2], pts[i][3]], c1: [b[2], b[3]], ease: 'linear', ...of }));
  }
  const [c0, c1] = m.centre;
  const out: LiveMove[] = [{ f0: m.f0, f1: m.f1, s0: m.scale0, s1: m.scale1, c0, c1, ease: m.ease, ...of }];
  if (m.hold_to) out.push({ f0: m.f1, f1: m.hold_to, s0: m.scale1, s1: m.scale1, c0: c1, c1, ease: 'hold', ...of });
  return out;
}

const clampCentre = (c: [number, number], s: number): [number, number] => {
  const h = 0.5 / Math.max(1, s);
  return [Math.min(1 - h, Math.max(h, c[0])), Math.min(1 - h, Math.max(h, c[1]))];
};
const round2 = (c: [number, number]): [number, number] => [r6(c[0]), r6(c[1])];

/** `reframe`: a punch-in holds the new scale and centre, a push-in ends on them. */
function reframed(m: LayMove, a: MoveAsk, cap: number): LayMove {
  const s1 = Math.min(Math.max(1, a.scale ?? m.scale1), Math.max(1, cap));
  const c1 = round2(clampCentre(a.centre ?? m.centre[1], s1));
  const { path: _path, ...rest } = m;
  if (m.kind === 'punch-in') return { ...rest, scale0: r6(s1), scale1: r6(s1), centre: [c1, c1] };
  return { ...rest, scale1: r6(Math.max(s1, m.scale0)), centre: [round2(clampCentre(m.centre[0], m.scale0)), c1] };
}
/** The framing of a punch-in on a box: its ease and its wide ends stay. */
function reboxed(m: LayMove, a: MoveAsk): LayMove {
  const old = Math.max(...m.path!.map((q) => q[1]));
  const peak = Math.min(m.room?.[1] ?? Infinity, Math.max(1, a.scale ?? old));
  const [x, y] = clampCentre(a.centre ?? m.centre[1], peak);
  const path = m.path!.map((q): Key => [q[0], r6(1 + ((q[1] - 1) * (peak - 1)) / Math.max(old - 1, 1e-9)), r6(x), r6(y)]);
  const end = path[path.length - 1];
  return { ...m, path, scale0: path[0][1], scale1: end[1], centre: [[path[0][2], path[0][3]], [end[2], end[3]]] };
}

/** The keyframes a box punch-in holds its view between (`_box_parts`). */
function boxParts(path: Key[]): [number, number] {
  const top = Math.max(...path.map((q) => q[1]));
  const at = path.flatMap((q, i) => (q[1] >= top - 1e-6 ? [i] : []));
  return [at[0], at[at.length - 1]];
}
/** `least_frames`: the fewest frames a move can take. */
export function leastFrames(m: LayMove, fps: number): number {
  const [n, half] = [m.f1 - m.f0, Math.max(1, even(0.5 * fps))];
  if (m.path) {
    const [a, b] = boxParts(m.path);
    return m.path[a][0] - m.f0 + m.f1 - m.path[b][0];
  }
  const [c0, c1] = m.centre;
  if (m.ease === 'hold' || (m.scale0 === m.scale1 && c0[0] === c1[0] && c0[1] === c1[1])) return half;
  const [seg] = segmentsOf({ ...m, hold_to: undefined });
  let fast = 0;
  let was: number[] | null = null;
  for (let f = m.f0; f < m.f1; f++) {
    const [s, x, y, w] = on(seg, f);
    const now = [s, x + w / 2, y + w / 2];
    if (was) fast = Math.max(fast, ...now.map((v, i) => Math.abs(v - was![i])));
    was = now;
  }
  const most = Math.max(n, half);
  let least = Math.min(most, Math.max(half, Math.ceil((n * fast) / MAX_RATE - 1e-9)));
  while (least < most && !smooth({ ...m, f0: 0, f1: least })) least++; // fewer frames take bigger steps than their share
  return least;
}

/** Where a move asked for at frame `at` goes: `fit_span`. Both also run tests/fixtures/put_moves.json. */
export function fitSpan(at: number, long: number, taken: [number, number][], frames: number, least: number): [number, number] | null {
  const free: [number, number][] = [];
  let end = 0;
  for (const [a, b] of [...[...taken].sort((x, y) => x[0] - y[0] || x[1] - y[1]), [frames, frames]]) {
    if (a - end >= least) free.push([end, a]);
    end = Math.max(end, b);
  }
  const far = ([a, b]: [number, number]) => Math.abs(Math.min(Math.max(at, a), b - least) - at);
  const [spot] = free.sort((x, y) => far(x) - far(y) || x[0] - y[0]);
  if (!spot) return null;
  const f0 = Math.min(Math.max(at, spot[0]), spot[1] - least);
  return [f0, Math.min(spot[1], f0 + Math.max(long, least))];
}
function frameOfTake(pieces: Piece[], t: number, fps: number, near: number): number | null {
  const all = pieces.flatMap((p) => (p.src0 - 1e-6 <= t && t < p.src1 ? [p.at + even((t - p.src0) * fps)] : []));
  return all.reduce<number | null>((best, f) => (best === null || Math.abs(f - near) < Math.abs(best - near) ? f : best), null);
}

/** One move after all that was asked. `asked`: something was asked of it; `timed`: its place too. */
export interface Placed extends LayMove { asked?: boolean; timed?: boolean }

/** `retime`: every move a person placed on its frames, clear of the others; the slow path gives way. */
function retimed(rows: Placed[], asks: MoveAsk[], pieces: Piece[], blocked: [number, number][], frames: number, fps: number): Placed[] {
  const want: { m: Placed; at: number; long: number; least: number }[] = [];
  for (const m of [...rows].sort((a, b) => a.f0 - b.f0)) {
    const a = asks.find((x) => sameMove(x, m));
    if (!a || !m.least || m.screen || (a.time === undefined && a.hold === undefined)) continue;
    const at = a.time === undefined ? m.f0 : frameOfTake(pieces, a.time, fps, m.f0);
    if (at === null) continue; // its new time is not in the edit any more: it stays
    const least = leastFrames(m, fps);
    want.push({ m, at, least, long: Math.max(least, a.hold === undefined ? m.f1 - m.f0 : even(a.hold * fps)) });
  }
  if (!want.length) return rows;
  let out = [...rows];
  const asked = new Set(want.map((x) => x.m));
  const fixed = [...blocked, ...rows.filter((m) => !asked.has(m) && !m.flow && !m.screen).map((m): [number, number] => [m.f0, m.f1])];
  const placed: { m: Placed; f0: number; f1: number }[] = [];
  const takes = () => [...fixed, ...placed.map((x): [number, number] => [x.f0, x.f1])];
  want.forEach(({ m, at, long, least }, n) => {
    const later = want.slice(n + 1).filter((x) => x.at < frames).map((x): [number, number] => [Math.max(0, x.at), Math.min(frames, x.at + x.long)]);
    const spot = fitSpan(at, long, [...takes(), ...later], frames, least) ?? fitSpan(at, long, takes(), frames, least);
    if (spot) placed.push({ m, f0: spot[0], f1: spot[1] });
    else out = out.filter((x) => x !== m);
  });
  const taken = takes();
  for (const { m, f0, f1 } of placed) {
    const { hold_to: _hold, ...rest } = m;
    const now: Placed = { ...rest, f0, f1, asked: true, timed: true };
    if (m.path) {
      const [a, b] = boxParts(m.path); // the zoom in and out keep their speed, the view between them gives
      const by = (part: Key[], d: number) => part.map((q): Key => [q[0] + d, q[1], q[2], q[3]]);
      now.path = [...by(m.path.slice(0, a + 1), f0 - m.f0), ...by(m.path.slice(b), f1 - m.f1)];
    } else if (m.ease !== 'hold' && m.scale1 > 1 + 1e-6) {
      const cut = pieces.map((p) => p.at + p.frames).find((x) => f1 <= x) ?? frames;
      const stay = Math.min(cut, ...taken.map(([a]) => a).filter((a) => a >= f1));
      if (stay > f1) now.hold_to = stay;
    }
    out = out.map((x) => (x === m ? now : x));
    const flow = out.filter((x) => x.flow);
    const gone = flow.filter((x) => x.f0 < (now.hold_to ?? f1) && f0 < x.f1);
    for (const g of gone) gone.push(...flow.filter((x) => !gone.includes(x) && (x.f1 === g.f0 || x.f0 === g.f1)));
    out = out.filter((x) => !gone.includes(x));
  }
  return out.sort((a, b) => a.f0 - b.f0);
}

/** Scale and the centre of the crop on every frame [a, b), as `sample` of render/camera.py has them. */
function sampled(segs: LiveMove[], a: number, b: number): [number, number, number][] {
  const out: [number, number, number][] = [];
  for (let f = a; f < b; f++) {
    const m = segs.filter((x) => x.f0 <= f && f < x.f1).at(-1);
    const [s, x, y, w] = m ? on(m, f) : [1, 0, 0, 1];
    out.push([s, x + w / 2, y + w / 2]);
  }
  return out;
}
/** `smoothness` of the moves step for a move without keyframes. */
function smooth(m: Shape): boolean {
  const rows = sampled(segmentsOf({ ...m, hold_to: undefined }), m.f0, m.f1);
  return [0, 1, 2].every((n) => {
    const d = rows.slice(1).map((r, i) => r[n] - rows[i][n]);
    const big = Math.max(0, ...d.map(Math.abs));
    if (big > MAX_RATE + 1e-9 || !(d.every((x) => x >= -1e-12) || d.every((x) => x <= 1e-12))) return false;
    return big < 1e-9 || Math.max(0, ...d.slice(1).map((x, i) => Math.abs(x - d[i]))) / big <= 0.5;
  });
}
const GLIDE_S = 1.5; // MIN_GLIDE_S
const REST_S = 0.5; // TURN_HOLD_S

/** `_no_small_steps`: a small step of the scale at a cut becomes none. A held punch that makes it goes, a move that starts
 * there starts from the view before the cut, and where nothing does, the view glides back or stays. */
function evened(rows: Placed[], lay: Pick<CameraLay, 'cuts' | 'min_step' | 'slow'>, pieces: Piece[]): Placed[] {
  const least = lay.min_step ?? 0;
  if (!(least > 0)) return rows;
  const slow = lay.slow ?? 0;
  let moves = [...rows];
  const pieceOf = (f: number) => pieces.find((p) => f < p.at + p.frames);
  for (const [f, hidden, out0, out1] of lay.cuts ?? []) {
    const p = pieces.find((x) => x.at === f);
    if (!p || moves.some((m) => m.timed && m.f0 < f && f < (m.hold_to ?? m.f1))) continue; // one put across the cut goes on over it
    const grid = p.frames / (out1 - out0); // the piece's own clock, as the step counts a second in it
    const at = (x: number) => r6(out0 + (x - p.at) / grid);
    const slowly = (m: Shape) => (Math.abs(m.scale1 - m.scale0) * ((m.f1 - m.f0) / (at(m.f1) - at(m.f0)))) / Math.max(1, m.f1 - m.f0) <= slow + 1e-9;
    for (let n = 0; n < 3; n++) {
      const [back, [s0, x0, y0], [s1, x1, y1]] = sampled(moves.flatMap(segmentsOf), f - 2, f + 1);
      const step = Math.abs(s1 - s0);
      if (step < 1e-4 || step >= least - 1e-9) break;
      const here = moves.filter((m) => m.f0 === f);
      const held = here.filter((m) => (m.kind === 'punch-in' || m.kind === 'cut-cover') && m.ease === 'hold' && !m.path);
      if (hidden && !held.length) break;
      if (held.length) {
        moves = moves.filter((m) => !held.includes(m));
        continue;
      }
      let gap: Placed | null = null;
      let move: Placed | undefined = here[0];
      if (!move) {
        const end = f + p.frames;
        const next = moves.filter((m) => f < m.f0 && m.f0 < end).reduce<Placed | undefined>((a, b) => (!a || b.f0 < a.f0 ? b : a), undefined);
        let start = next ? next.f0 : end;
        const rest = even(REST_S * grid);
        const long = Math.ceil(Math.max(GLIDE_S, step / slow) * grid - 1e-9);
        const made = (f1: number, to: number, cx: number, cy: number, ease: string): Placed => ({ id: '', kind: s0 > s1 ? 'pull-out' : 'push-in', t: -1, f0: f, f1, scale0: r6(s0), scale1: r6(to), centre: [round2([x0, y0]), round2([cx, cy])], ease });
        if (f + long <= (next ? start - rest : start)) gap = made(f + long, s1, x1, y1, 'ease-out');
        if (!gap || !smooth(gap) || !slowly(gap)) {
          // a rushed glide would be the step again: the view stays up to the next move
          move = next;
          if (move && (f > 1 ? s0 - back[0] : 0) * (move.scale1 - s0) < 0) {
            start = Math.max(start, f + rest);
            if (start >= move.f1) break;
          }
          gap = made(start, s0, x0, y0, 'hold');
        }
      }
      if (move) {
        if (move.asked || move.path || move.ease === 'hold') break;
        const now: Placed = { ...move, ...(gap ? { f0: gap.f1 } : {}), scale0: r6(s0), centre: [round2([x0, y0]), move.centre[1]] };
        if (Math.abs(now.scale1 - now.scale0) > 1e-9) now.kind = now.scale1 > now.scale0 ? 'push-in' : 'pull-out';
        if (!smooth(now)) break;
        const turns = moves.some((m) => pieceOf(m.f0) === p && m.f0 === now.f1 && (m.scale1 - m.scale0) * (now.scale1 - now.scale0) < 0);
        if ((['push-in', 'pull-out'].includes(now.kind) && !slowly(now)) || turns) break;
        moves = moves.map((m) => (m === move ? now : m));
      }
      if (gap) moves.push(gap);
    }
  }
  return moves.sort((a, b) => a.f0 - b.f0);
}

/** The camera with all that was asked of it, as `plan` of the moves step lays it: the framings, then the places, then the
 * small steps at the cuts. */
export function layMoves(lay: Omit<CameraLay, 'asks'>, asks: MoveAsk[], pieces: Piece[], frames: number, fps: number): Placed[] {
  const step = lay.close_step ?? 0;
  const framed = asks.filter((a) => a.centre !== undefined || a.scale !== undefined);
  const of = (m: LayMove) => (m.flow || !m.room ? undefined : framed.find((a) => sameMove(a, m)));
  let rows: Placed[] = lay.moves.flatMap((m) => {
    const a = m.close ? of(m) : undefined;
    if (!a) return [m];
    const asked = a.scale ?? m.scale1;
    if (asked < 1 + MIN_STEP) return []; // pulled out to the whole picture: it goes
    return [{ ...reframed(m, { ...a, scale: Math.max(asked, m.room![0]) }, m.room![1] ?? Infinity), asked: true }];
  });
  rows = rows.map((m) => {
    const a = m.close ? undefined : of(m);
    if (!a) return m;
    if (BOX.includes(m.kind) && m.path) return reboxed(m, a);
    const up = rows.find((q) => q.close && q.f0 === m.f1)?.scale0 ?? Infinity;
    return { ...reframed(m, a, Math.min(m.room![1] ?? Infinity, up - step)), asked: true };
  });
  const screens = rows.filter((m) => m.screen);
  const own = evened(retimed(rows.filter((m) => !m.screen), asks, pieces, lay.blocked, frames, fps), lay, pieces);
  return [...own, ...screens].sort((a, b) => a.f0 - b.f0);
}
