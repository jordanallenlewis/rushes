// The planned edit as the player shows it before it is rendered (#1050). `GET /live` gives the render's own plan in
// output frames (src/rushes/serve/live_plan.py); `changed` puts what the person has changed on top of it, and
// `liveBoard` turns the result into something lib/boardPlayer.ts can play. Pure, so a change shows at once.
//
// Invariants:
// - `moveAt` is `Seg.at` + `rect` of src/rushes/render/camera.py; both run the cases of tests/fixtures/live_moves.json.
// - What a change does to the length moves everything after it, and what belongs to a removed piece goes with it.
import type { Insert, PlayBoard, Shot, SoundPiece, Draw } from './boardPlayer';
import type { Change } from './changes';
import { arrangeable, marginFor, placeBox } from './arrange';
import { mountLetters, putCues, putEvents, retext, type Letters } from './letters';
import { captionWithout, stretches } from './words';
import type { Box, CutEntry, DirectionAnswer, ReviewPack } from './types';

export interface LiveMove { f0: number; f1: number; s0: number; s1: number; c0: [number, number]; c1: [number, number]; ease: string; /** Set by `changed`: the move of the review it is part of. */ of?: string }
export interface Colour { curves?: number[][]; colour?: number }
/** `runs`: [offset in the piece, first frame of the recording, frames, held]. */
export interface LivePiece {
  at: number; frames: number; start: number; src0: number; src1: number; runs: [number, number, number, boolean][]; finished?: string;
  /** Set by `changed`: which planned piece it is (null: brought back), and how many of its first frames are cut off. */
  was?: number | null; off?: number;
  /** With `was`: where it lies in the mix that was made of the plan, and for how many frames. */
  mixed?: number; kept?: number;
}
export interface LiveLayer {
  id: string; owner: string; kind?: string; out0: number; out1: number; box: [number, number, number, number]; z: number; base?: boolean;
  fade?: { in: number; out: number; ease?: string } | null; plate?: { blur: number; dim: number } | null; plain?: boolean;
  key: string; file?: string; still?: string; ready?: boolean;
  /** Set on a see-through clip: one picture of it ('' while it is made), for a browser that cannot play it. */
  clear?: string;
}
/** Frames [f0, f1) of a scene of large words show the picture from (x, y) on, 1/s of it: `Framing` of render/aside.py. */
export interface LiveFraming { f0: number; f1: number; scene0: number; scene1: number; lead: number; tail: number; x: number; y: number; s: number }
export interface LivePlan {
  state: 'ready'; rev: string; width: number; height: number; fps: [number, number]; frames: number; fit: string; source_size: [number, number];
  sources: Record<string, { key: string; files: (string | null)[]; chunk: number; fps: number }>;
  pieces: LivePiece[]; colour: Colour; shades: [number, number, Colour][]; moves: LiveMove[]; framing?: LiveFraming[]; dissolves: [number, number][]; layers: LiveLayer[];
  captions: Letters | null; sound: { mix: string | null; voice: string | null; offset: number; stamp: string };
  fade_in: number; fade_out: number; intro: [number, number] | null;
  pip: { corner: string; size: number; margin: number; offset: number; aspect: number } | null;
  /** Beats of the music under the edit, seconds of the plan. */
  beats?: number[];
  stamps: Record<string, string>; ready: Record<string, boolean>; stand_ins: { id: string; say: string; ready: boolean }[]; making: number;
}
export interface Waiting {
  id: string; kind: 'review' | 'chat'; say: string; state: 'waiting' | 'applied' | 'refused'; why: string | null; result: unknown;
  /** chat: what the message was read as. */
  changes?: DirectionAnswer['changes'];
}
export type LiveAnswer = ({ state: 'none' } | { state: 'ready'; same: true; rev: string; making: number } | (LivePlan & { same?: undefined })) & { waiting: Waiting[] };
export interface LiveUrls { light(key: string, path: string): string; still(key: string, at: number): string; sound(name: string, stamp: string): string; font(key: string): string }

export const rate = (p: Pick<LivePlan, 'fps'>) => p.fps[0] / p.fps[1];

// ---- the camera ----

function ease(name: string, x: number): number {
  const u = Math.min(1, Math.max(0, x));
  if (name === 'linear') return u;
  if (name === 'ease-in-out') return 0.5 - 0.5 * Math.cos(Math.PI * u);
  if (name === 'ease-in') return u * u;
  if (name === 'ease-out') return 1 - (1 - u) ** 2;
  return 0; // hold
}
/** The part of the recording's picture that frame `f` shows: [x, y, size], shares of its width and height. */
export function moveAt(moves: LiveMove[], f: number): [number, number, number] {
  const m = moves.filter((x) => x.f0 <= f && f < x.f1).at(-1);
  if (!m) return [0, 0, 1];
  const e = ease(m.ease, (f - m.f0) / Math.max(1, m.f1 - 1 - m.f0));
  const s = m.s0 + (m.s1 - m.s0) * e;
  const d = 1 / m.s0 - 1 / m.s1;
  const v = Math.abs(d) < 1e-12 ? e : (1 / m.s0 - 1 / s) / d;
  const w = 1 / Math.max(1, s);
  const at = (a: number, b: number) => Math.min(1 - w, Math.max(0, a + (b - a) * v - w / 2));
  return [at(m.c0[0], m.c1[0]), at(m.c0[1], m.c1[1]), w];
}
/** The speaker moved aside for large words on frame `f`: [x, y, size] of the frame shown, eased as `place.glide` does. */
export function framingAt(rows: LiveFraming[] | undefined, f: number): [number, number, number] {
  const g = rows?.find((r) => r.f0 <= f && f < r.f1);
  if (!g) return [0, 0, 1];
  const into = g.lead > 0 ? ease('ease-in-out', (f - g.scene0 + 1) / (g.lead + 1)) : 1;
  const back = g.tail > 0 ? ease('ease-in-out', (g.scene1 - f) / (g.tail + 1)) : 1;
  const u = Math.min(into, back);
  return [u * g.x, u * g.y, 1 - u + u / g.s];
}
/** Where the recording's whole picture lies in the frame: [x, y, w, h], shares of the frame. */
export function pictureIn(p: Pick<LivePlan, 'fit' | 'width' | 'height' | 'source_size'>): [number, number, number, number] {
  const [sw, sh] = p.source_size;
  if (!sw || !sh) return [0, 0, 1, 1];
  const [kx, ky] = [p.width / sw, p.height / sh];
  const k = p.fit === 'crop' ? Math.max(kx, ky) : Math.min(kx, ky);
  const [w, h] = [(sw * k) / p.width, (sh * k) / p.height];
  return [(1 - w) / 2, (1 - h) / 2, w, h];
}

// ---- changes ----

interface Lay { pieces: LivePiece[]; frames: number }
const near = (a: number, b: number, by = 0.03) => Math.abs(a - b) <= by;

function relay(pieces: LivePiece[]): Lay {
  let at = 0;
  const out = pieces.map((p) => {
    const q = { ...p, at };
    at += p.frames;
    return q;
  });
  return { pieces: out, frames: at };
}

/** The piece over other seconds of the recording: what it kept keeps its frames, what comes in is read from there. */
function stretch(p: LivePiece, src0: number, src1: number, fps: number): LivePiece {
  const head = Math.round((src0 - p.src0) * fps);
  const frames = Math.max(1, Math.round((src1 - src0) * fps));
  return { ...p, src0, src1, start: p.start + head, frames, off: (p.off ?? 0) + head, finished: undefined, runs: [[0, Math.max(0, p.start + head), frames, false]] };
}

/** Where the dragged edges end up: the cut fits its edges around whole sentences (feedback.edge_effect). */
export function settledEdges(pack: ReviewPack, c: CutEntry, edges: { src0?: number; src1?: number }): [number, number] {
  const [n0, n1] = [edges.src0 ?? c.src0, edges.src1 ?? c.src1];
  const said = c.sentences ?? [];
  if (!said.length) return [n0, n1];
  const mid = (a: number, b: number) => (a + b) / 2;
  const all = [...said, ...pack.removed.filter((r) => r.sid != null)].map((s) => [s.src0, s.src1] as const);
  const inside = all.filter(([a, b]) => mid(Math.max(a, Math.min(c.src0, a)), b) >= n0 && mid(a, b) <= n1);
  if (!inside.length) return [n0, n1];
  const [lead, tail] = [said[0].src0 - c.src0, c.src1 - said.at(-1)!.src1];
  const first = Math.min(...inside.map(([a]) => a));
  const last = Math.max(...inside.map(([, b]) => b));
  return [
    edges.src0 === undefined || near(n0, c.src0) ? c.src0 : n0 < c.src0 && first >= said[0].src0 - 1e-6 ? n0 : first - lead,
    edges.src1 === undefined || near(n1, c.src1) ? c.src1 : n1 > c.src1 && last <= said.at(-1)!.src1 + 1e-6 ? n1 : last + tail,
  ];
}

/** The pieces a planned one becomes when words go out of it or come back: what stays keeps its frames. */
function reworded(p: LivePiece, c: CutEntry, asked: NonNullable<Change['fb']>['words'], fps: number): LivePiece[] {
  const { out, back } = stretches(c, asked ?? {});
  let kept: [number, number][] = [[p.src0, p.src1]];
  for (const [a, b] of out) kept = kept.flatMap(([x, y]): [number, number][] => (b <= x || y <= a ? [[x, y]] : [[x, Math.max(x, a)], [Math.min(y, b), y]]));
  for (const [a, b] of back) {
    const i = kept.findIndex(([x, y]) => a <= y + 0.1 && x - 0.1 <= b);
    if (i < 0) kept.push([a, b]);
    else kept[i] = [Math.min(kept[i][0], a), Math.max(kept[i][1], b)];
  }
  const part = (x: number, y: number) => (near(x, p.src0, 1e-6) && near(y, p.src1, 1e-6) ? p : stretch(p, x, y, fps));
  return kept.filter(([x, y]) => (y - x) * fps >= 1).sort((a, b) => a[0] - b[0]).map(([x, y]) => part(x, y));
}
/** The part of planned piece `was` that shows its frame `f` now; the last one that starts before it. */
const partAt = (pieces: LivePiece[], was: number, f: number) => {
  const own = pieces.filter((p) => p.was === was);
  return own.filter((p) => (p.off ?? 0) <= f).at(-1) ?? own[0];
};

// ---- a person's timing of camera moves and captions ----

/** Where a move asked for at frame `at` goes: `fit_span` of src/rushes/picture/moves.py. Both run the cases of
 * tests/fixtures/put_moves.json. */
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

/** Where a caption or a camera move lands when it is dragged there: between the captions beside it, or clear of the other
 * moves. Seconds of the plan; `keeps`: all of it moves, so it stops at a neighbour instead of getting shorter, where there is room. */
export function lands(pack: ReviewPack, plan: LivePlan | null, id: string, to: { t0: number; t1: number }, keeps: boolean, changes: Change[]): { t0: number; t1: number } {
  const fps = pack.out_fps;
  const f = (t: number) => Math.round(t * fps);
  const end = f(pack.runtime);
  const now = (e: { id: string }, t0: number, t1: number): [number, number] => {
    const fb = e.id === id ? undefined : changes.find((c) => c.id === e.id)?.fb;
    const at = fb?.time ?? t0;
    return [f(at), f(at + (fb?.hold ?? t1 - t0))];
  };
  const long = f(to.t1) - f(to.t0);
  let got: [number, number] | null = null;
  const k = pack.captions.findIndex((c) => c.id === id);
  if (k >= 0) {
    const [gap, flash] = [plan?.captions?.gap ?? 2, plan?.captions?.flash ?? Math.ceil(fps / 2)];
    const all = pack.captions.map((c) => now(c, c.t0, c.t1));
    const latest = (k + 1 < all.length ? all[k + 1][1] - flash - gap : end) - long;
    const at = keeps && latest >= (k ? all[k - 1][0] + flash + gap : 0) ? Math.min(f(to.t0), latest) : f(to.t0);
    putCues(all, [[k, at, long]], end, gap, flash);
    got = all[k];
  } else {
    const m = pack.moves?.find((x) => x.id === id);
    if (!m?.least) return to;
    const taken = (pack.moves ?? []).filter((x) => x.id !== id && !x.flow && x.kind !== 'dissolve').map((x) => now(x, x.out0, x.out1));
    const least = Math.round(m.least * fps);
    got = fitSpan(f(to.t0), long, taken, end, least);
    const whole = got && keeps && got[1] - got[0] < long ? fitSpan(got[1] - long, long, taken, end, long) : null;
    if (whole && whole[0] !== f(m.out0)) got = whole; // between two moves that touch it, it starts later and gets shorter
  }
  return got ? { t0: got[0] / fps, t1: got[1] / fps } : { t0: 0, t1: 0 };
}

/** One camera move on other frames, with what it stays on after it: `retime` of src/rushes/picture/moves.py. */
function retimed(moves: LiveMove[], m: { id: string; least: number }, at: number | null, long: number | null, plan: Pick<LivePlan, 'pieces' | 'frames'>, flow: Set<string>): LiveMove[] {
  const own = moves.filter((x) => x.of === m.id).sort((a, b) => a.f0 - b.f0);
  const last = own.at(-1);
  const stays = own.length > 1 && last!.ease === 'hold' && own[0].ease !== 'linear' ? own.pop()! : null;
  if (!own.length) return moves;
  const [f0, f1] = [own[0].f0, own.at(-1)!.f1];
  const others = moves.filter((x) => x.of !== m.id);
  const taken = others.filter((x) => !flow.has(x.of ?? '')).map((x): [number, number] => [x.f0, x.f1]);
  const spot = fitSpan(at ?? f0, long ?? f1 - f0, taken, plan.frames, m.least);
  if (!spot) return moves;
  const [d0, d1] = [spot[0] - f0, spot[1] - f1];
  let put: LiveMove[];
  if (own.length === 1) put = [{ ...own[0], f0: spot[0], f1: spot[1] }];
  else {
    const top = Math.max(...own.map((x) => x.s1));
    const peak = own.findIndex((x) => x.s1 >= top - 1e-6); // the zoom in and out keep their speed
    const held = own[peak + 1] && own[peak + 1].s0 === own[peak + 1].s1 ? peak + 1 : -1;
    put = own.map((x, i) => (i === held ? { ...x, f0: x.f0 + d0, f1: x.f1 + d1 } : i <= peak ? { ...x, f0: x.f0 + d0, f1: x.f1 + d0 } : { ...x, f0: x.f0 + d1, f1: x.f1 + d1 }));
    if (held < 0 && d1 > d0) put.splice(peak + 1, 0, { ...own[peak], f0: own[peak].f1 - 1 + d0, f1: own[peak].f1 + d1, s0: top, s1: top, c0: own[peak].c1, ease: 'linear' });
  }
  const [a, , end] = [spot[0], 0, spot[1]];
  let to = end;
  if (own.length === 1 && own[0].ease !== 'hold' && own[0].s1 > 1 + 1e-6) {
    const cut = plan.pieces.map((p) => p.at + p.frames).find((x) => x >= end) ?? plan.frames;
    to = Math.min(cut, ...taken.map(([x]) => x).filter((x) => x >= end));
    if (to > end) put.push({ ...(stays ?? own[0]), of: m.id, f0: end, f1: to, s0: own[0].s1, s1: own[0].s1, c0: own[0].c1, c1: own[0].c1, ease: 'hold' });
  }
  const slow = others.filter((x) => flow.has(x.of ?? ''));
  const gone = slow.filter((x) => x.f0 < to && a < x.f1);
  for (const g of gone) gone.push(...slow.filter((x) => !gone.includes(x) && (x.f1 === g.f0 || x.f0 === g.f1)));
  return [...others.filter((x) => !gone.includes(x)), ...put].sort((x, y) => x.f0 - y.f0);
}

export interface Votes { [id: string]: { action: string } | undefined }
interface Listed { id: string; out0: number; out1: number }

/** The plan with the person's changes on top. The same object when nothing in it changes. */
export function changed(plan: LivePlan, pack: ReviewPack | null, changes: Change[], votes: Votes): LivePlan {
  if (!pack) return plan;
  const fps = rate(plan);
  const gone = (id: string) => votes[id]?.action === 'reject' || changes.some((c) => c.id === id && c.action === 'reject');
  const of = (id: string) => changes.find((c) => c.id === id)?.fb;
  const touchedMove = (id: string) => gone(id) || !!of(id);
  /** The renderer's stretches of one move of the review, with what it stays on after it. */
  const stretchesOf = (m: Listed) => {
    const [f0, f1] = [Math.round(m.out0 * fps), Math.round(m.out1 * fps)];
    return plan.moves.filter((x) => (x.f0 >= f0 && x.f1 <= f1) || (x.f0 === f1 && x.ease === 'hold' && plan.moves.some((y) => y.f1 === f1 && y.f0 >= f0 && y.ease !== 'hold' && y.s1 === x.s0)));
  };
  let base = plan.moves;
  if ((pack.moves ?? []).some((m) => touchedMove(m.id))) {
    const names = new Map<LiveMove, string>();
    for (const m of pack.moves ?? []) if (m.kind !== 'dissolve') for (const x of stretchesOf(m)) if (!names.has(x)) names.set(x, m.id);
    base = plan.moves.map((x) => ({ ...x, of: names.get(x) }));
  }
  let out = base === plan.moves ? plan : { ...plan, moves: base };

  // -- the cut
  const cutOf = (p: LivePiece) => pack.cuts.find((c) => near(c.src0, p.src0, 1e-3) && c.f0 === p.at);
  let touched = false;
  let pieces: LivePiece[] = [];
  plan.pieces.forEach((p, i) => {
    const c = cutOf(p);
    const own = { ...p, was: i, off: 0, mixed: p.at, kept: p.frames };
    if (c && gone(c.id)) return void (touched = true);
    const { edges, words } = (c && of(c.id)) ?? {};
    if (!c || !(edges || words)) return void pieces.push(own);
    touched = true;
    const long = edges ? stretch(own, ...settledEdges(pack, c, edges), fps) : own;
    pieces.push(...(words ? reworded(long, c, words, fps) : [long]));
  });
  const lead = plan.pieces.length ? plan.pieces[0].start - plan.pieces[0].src0 * fps : 0;
  for (const r of pack.removed) {
    if (!gone(r.id)) continue; // a rejected removal is a sentence that comes back
    if (pieces.some((p) => p.src0 <= r.src0 && r.src1 <= p.src1)) continue;
    touched = true;
    const start = Math.max(0, Math.round(r.src0 * fps + lead));
    const frames = Math.max(1, Math.round((r.src1 - r.src0) * fps));
    const back: LivePiece = { at: 0, frames, start, src0: r.src0, src1: r.src1, runs: [[0, start, frames, false]], was: null, off: 0 };
    const next = pieces.findIndex((p) => p.src0 >= r.src0);
    pieces = next < 0 ? [...pieces, back] : [...pieces.slice(0, next), back, ...pieces.slice(next)];
  }
  if (touched && pieces.length) {
    const lay = relay(pieces);
    /** Output frames of the plan -> of the changed cut; null when all of it is gone. */
    const span = (f0: number, f1: number): [number, number] | null => {
      let [a, b] = [Infinity, -Infinity];
      for (const p of lay.pieces) {
        if (p.was == null) continue;
        const o = plan.pieces[p.was];
        const [lo, hi] = [Math.max(f0, o.at), Math.min(f1, o.at + o.frames)];
        if (hi <= lo) continue;
        const to = (f: number) => p.at + Math.min(p.frames, Math.max(0, f - o.at - (p.off ?? 0)));
        if (to(hi) <= to(lo)) continue;
        [a, b] = [Math.min(a, to(lo)), Math.max(b, to(hi))];
      }
      return b > a ? [a, b] : null;
    };
    const seconds = <T extends { t0: number; t1: number }>(e: T): T[] => {
      const got = span(Math.round(e.t0 * fps), Math.max(Math.round(e.t0 * fps) + 1, Math.round(e.t1 * fps)));
      return got ? [{ ...e, t0: (got[0] - 0.2) / fps, t1: (got[1] - 0.2) / fps }] : [];
    };
    out = {
      ...out, pieces: lay.pieces, frames: lay.frames,
      moves: base.flatMap((m) => { const g = span(m.f0, m.f1); return g ? [{ ...m, f0: g[0], f1: g[1] }] : []; }),
      framing: plan.framing?.flatMap((g) => {
        const [own, scene] = [span(g.f0, g.f1), span(g.scene0, g.scene1)];
        return own && scene ? [{ ...g, f0: own[0], f1: own[1], scene0: scene[0], scene1: scene[1] }] : [];
      }),
      shades: plan.shades.flatMap(([a, b, c]) => { const g = span(a, b); return g ? [[g[0], g[1], c] as [number, number, Colour]] : []; }),
      layers: plan.layers.flatMap((l) => { const g = span(Math.round(l.out0 * fps), Math.round(l.out1 * fps)); return g ? [{ ...l, out0: g[0] / fps, out1: g[1] / fps }] : []; }),
      dissolves: plan.dissolves.flatMap(([f, n]) => {
        const i = plan.pieces.findIndex((p) => p.at === f);
        const k = lay.pieces.findIndex((p) => p.was === i);
        return k > 0 && lay.pieces[k - 1].was === i - 1 ? [[lay.pieces[k].at, n] as [number, number]] : [];
      }),
      captions: plan.captions && { ...plan.captions, events: plan.captions.events.flatMap(seconds) },
    };
  }

  // -- everything else is found by where the plan has it, then changed where it is now
  const now = new Map(out.layers.map((l) => [l.id, l]));
  const layerOf = (e: Listed, owner?: string) =>
    plan.layers.find((l) => near(l.out0, e.out0) && near(l.out1, e.out1) && (!owner || l.owner === owner));
  const put = (l: LiveLayer | undefined, to: Partial<LiveLayer> | null) => {
    const cur = l && now.get(l.id);
    if (!cur) return;
    if (to) now.set(l.id, { ...cur, ...to });
    else now.delete(l.id);
  };
  const boxOf = (l: LiveLayer): Box => ({ x: l.box[0], y: l.box[1], w: l.box[2], h: l.box[3] });
  const timed: [Listed[] | undefined, string][] = [[pack.graphics, 'graphics'], [pack.broll, 'broll'], [pack.cards, 'cards'], [pack.layout, 'layout'], [pack.overlays, '']];
  for (const [list, owner] of timed) {
    for (const e of list ?? []) {
      const l = layerOf(e, owner || undefined);
      if (gone(e.id)) put(l, null);
      const fb = of(e.id);
      const cur = l && now.get(l.id);
      if (!fb || !cur) continue;
      const out0 = fb.time ?? cur.out0;
      put(l, { out0, out1: out0 + (fb.hold ?? cur.out1 - cur.out0) });
      const ar = arrangeable(e.id, owner || (e as { owner?: string }).owner);
      const { corner, size } = (fb.params ?? {}) as { corner?: string; size?: number };
      if (ar && (fb.place || corner || size)) {
        const b = boxOf(cur);
        const sized = size ? { ...b, w: size, h: (b.h * size) / b.w } : b;
        const place = fb.place ?? corner;
        const to = place ? placeBox(sized, place, marginFor(ar)) : sized;
        put(l, { box: [to.x, to.y, to.w, to.h] });
      }
    }
  }
  /** A time of the plan where it plays in the changed cut. */
  const shift = (t: number) => {
    if (out.pieces === plan.pieces) return t;
    const f = Math.round(t * fps);
    const p = plan.pieces.findIndex((x) => x.at <= f && f < x.at + x.frames);
    const q = p < 0 ? undefined : partAt(out.pieces, p, f - plan.pieces[p].at);
    return q ? t + (q.at - (q.off ?? 0) - plan.pieces[p].at) / fps : t;
  };
  let moves = out.moves;
  const flow = new Set((pack.moves ?? []).filter((m) => m.flow).map((m) => m.id));
  for (const m of pack.moves ?? []) {
    if (gone(m.id)) moves = moves.filter((x) => x.of !== m.id);
    const fb = of(m.id);
    const to = fb?.params as { centre?: [number, number]; scale?: number } | undefined;
    if (to) {
      const wide = Math.max(1, ...moves.filter((x) => x.of === m.id).flatMap((x) => [x.s0, x.s1]));
      const k = (s: number) => (s === wide && to.scale ? to.scale : s);
      const c = (was: [number, number], s: number): [number, number] => (s === wide && to.centre ? to.centre : was);
      moves = moves.map((x) => (x.of === m.id ? { ...x, s0: k(x.s0), s1: k(x.s1), c0: c(x.c0, x.s0), c1: c(x.c1, x.s1) } : x));
    }
    if (m.least && (fb?.time !== undefined || fb?.hold !== undefined))
      moves = retimed(moves, { id: m.id, least: Math.round(m.least * fps) }, fb.time === undefined ? null : Math.round(shift(fb.time) * fps), fb.hold === undefined ? null : Math.round(fb.hold * fps), out, flow);
  }
  const removedCovers = (pack.moves ?? []).filter((m) => m.id.startsWith('cover:') && gone(m.id));
  const dissolves = out.dissolves.filter(([f]) => !removedCovers.some((m) => Math.round(m.out0 * fps) <= f && f <= Math.round(m.out1 * fps)));

  let captions = out.captions;
  if (captions) {
    let events = captions.events;
    const line = changes.find((c) => c.profile && 'captions.position' in c.profile)?.profile?.['captions.position'] as number | undefined;
    for (const c of pack.captions) {
      const [t0, t1] = [shift(c.t0), shift(c.t1)];
      if (gone(c.id)) events = events.filter((e) => (e.t0 + e.t1) / 2 < t0 || (e.t0 + e.t1) / 2 >= t1);
      const text = of(c.id)?.text ?? captionWithout(pack, c, changes) ?? undefined;
      if (text === '') events = events.filter((e) => (e.t0 + e.t1) / 2 < t0 || (e.t0 + e.t1) / 2 >= t1);
      else if (text !== undefined) events = retext(events, t0, t1, text);
    }
    if (changes.some((c) => c.id.startsWith('caption:') && (c.fb?.time !== undefined || c.fb?.hold !== undefined))) {
      const cues = pack.captions.filter((c) => !gone(c.id));
      const was = cues.map((c): [number, number] => [Math.round(shift(c.t0) * fps), Math.round(shift(c.t0) * fps) + Math.round((c.t1 - c.t0) * fps)]);
      const now = was.map((x): [number, number] => [...x]);
      const asked = cues.flatMap((c, k): [number, number | null, number | null][] => {
        const fb = c.word_t0 === undefined ? undefined : of(c.id);
        return fb?.time === undefined && fb?.hold === undefined ? [] : [[k, fb.time === undefined ? null : Math.round(shift(fb.time) * fps), fb.hold === undefined ? null : Math.round(fb.hold * fps)]];
      });
      // the ones that give way first, so a cue never takes in the events of the one beside it
      const did = putCues(now, asked, out.frames, captions.gap ?? 2, captions.flash ?? Math.ceil(fps / 2));
      const own = did.map((k) => events.filter((e) => { const mid = ((e.t0 + e.t1) / 2) * fps; return mid >= was[k][0] && mid < was[k][1]; }));
      const all = new Set(own.flat());
      events = [...events.filter((e) => !all.has(e)), ...did.flatMap((k, i) => putEvents(own[i], was[k], now[k], fps))];
    }
    if (line !== undefined) {
      const by = (t0: number, t1: number) => {
        const c = pack.captions.find((x) => shift(x.t0) <= (t0 + t1) / 2 && (t0 + t1) / 2 < shift(x.t1));
        return (line - (c?.placement?.baseline ?? line)) * captions!.h;
      };
      events = events.map((e) => {
        const dy = by(e.t0, e.t1);
        const down = (y: number[]) => y.map((v, i) => (i === 1 || i === 3 ? v + dy : v));
        return { ...e, spans: e.spans.map((s) => (s.tags?.pos ? { ...s, tags: { ...s.tags, pos: down(s.tags.pos) as [number, number] } } : s.tags?.move ? { ...s, tags: { ...s.tags, move: down(s.tags.move) } } : s)) };
      });
    }
    if (events !== captions.events) captions = { ...captions, events };
  }
  const beds = (pack.sound ?? []).filter((x) => /^(music|ambience):/.test(x.id));
  const hits = (pack.sound ?? []).filter((x) => x.id.startsWith('sfx:'));
  let mix = out.sound.mix;
  if (mix === 'mix_sfx.wav' && hits.length && hits.every((x) => gone(x.id))) mix = 'mix.wav';
  if (mix && beds.length && beds.every((x) => gone(x.id))) mix = 'voice_bus.wav';
  const layers = out.layers.map((l) => now.get(l.id)).filter((l): l is LiveLayer => !!l);
  return { ...out, layers, moves, dissolves, captions, sound: { ...out.sound, mix } };
}

/** What a change does that is only heard or seen after the update, in one sentence; null when the player shows it all. */
export function notShown(pack: ReviewPack | null, plan: LivePlan | null, changes: Change[], votes: Votes): string | null {
  if (!pack || !plan) return null;
  const gone = (id: string) => votes[id]?.action === 'reject' || changes.some((c) => c.id === id && c.action === 'reject');
  const some = (list: { id: string }[]) => list.some((x) => gone(x.id)) && !list.every((x) => gone(x.id));
  const sound = pack.sound ?? [];
  if (some(sound.filter((x) => /^(music|ambience):/.test(x.id))) || some(sound.filter((x) => x.id.startsWith('sfx:')))) return 'You hear this change after the update.';
  if (changes.some((c) => Object.keys(c.profile ?? {}).some((k) => k !== 'captions.position'))) return 'This change shows after the update.';
  if (changes.some((c) => c.id.startsWith('graphic:') && c.fb?.params)) return 'The new words of the card are drawn with the update.';
  const cut = pack.cuts.some((c) => gone(c.id) || changes.some((x) => x.id === c.id && (x.fb?.edges || x.fb?.words))) || pack.removed.some((r) => gone(r.id));
  if (changes.some((c) => c.fb?.words?.back)) return 'The word that comes back is in the captions after the update.';
  if (cut && plan.sound.mix) return 'The music is laid under the new cut with the update.';
  return null;
}

// ---- time ----

/** What the changes brought in, which has no time in the plan: `n` frames that play from `from` on, at the join `at`. */
export interface Back { at: number; from: number; n: number }
export function broughtIn(plan: LivePlan, now: LivePlan): Back[] {
  const out: Back[] = [];
  const add = (at: number, from: number, n: number) => {
    const last = out.at(-1);
    if (n <= 0) return;
    if (last && last.at === at && last.from + last.n === from) last.n += n;
    else out.push({ at, from, n });
  };
  if (now.pieces === plan.pieces) return out;
  now.pieces.forEach((p, i) => {
    if (p.was == null) {
      const next = now.pieces.slice(i).find((x) => x.was != null);
      return add(next ? plan.pieces[next.was!].at : plan.frames, p.at, p.frames);
    }
    const o = plan.pieces[p.was];
    const off = p.off ?? 0;
    add(o.at, p.at, Math.min(p.frames, -off));
    const kept = Math.max(0, o.frames - off);
    add(o.at + o.frames, p.at + kept, p.frames - kept);
  });
  return out;
}
/** Where a second of the recording plays, nearest to `by`; null when it is not in the edit. */
export function playsAt(now: LivePlan, src: number, by = 0): number | null {
  const fps = rate(now);
  const all = now.pieces.flatMap((p) => {
    const f = Math.round((src - p.src0) * fps);
    return f >= 0 && f < p.frames ? [(p.at + f) / fps] : [];
  });
  return all.sort((a, b) => Math.abs(a - by) - Math.abs(b - by))[0] ?? null;
}
/** The second of the recording that plays at `t`. */
export function recordedAt(now: LivePlan, t: number): number | null {
  const fps = rate(now);
  const p = now.pieces.find((x) => t * fps < x.at + x.frames - 1e-6);
  return p ? p.src0 + (t * fps - p.at) / fps : null;
}

/** Seconds of the plan (which the timeline shows) to seconds of the changed edit (which plays), and back. What a change
 * took out is at the cut that closed over it. What it brought in is at the join it opened, `into` says how far in; the
 * join itself is the first moment of it, so that Play from there plays it. */
export interface Clock { toPlay(t: number, into?: number | null): number; toPlan(t: number): number; into(t: number): number | null }
export function clock(plan: LivePlan, now: LivePlan): Clock {
  if (now.pieces === plan.pieces) return { toPlay: (t) => t, toPlan: (t) => t, into: () => null };
  const fps = rate(plan);
  const backs = broughtIn(plan, now);
  return {
    toPlay(t, into) {
      const f = t * fps;
      const back = backs.find((b) => Math.abs(b.at - f) < 0.02);
      if (back) return (back.from + Math.min(back.n, Math.max(0, (into ?? 0) * fps))) / fps;
      const k = Math.max(0, plan.pieces.findIndex((p) => f < p.at + p.frames - 1e-6));
      const p = partAt(now.pieces, k, f - plan.pieces[k].at);
      if (p) return (p.at + Math.min(p.frames, Math.max(0, f - plan.pieces[k].at - (p.off ?? 0)))) / fps;
      return (now.pieces.find((x) => (x.was ?? -1) > k)?.at ?? now.frames) / fps;
    },
    toPlan(t) {
      const f = t * fps;
      const back = backs.find((b) => b.from <= f + 1e-6 && f < b.from + b.n - 1e-6);
      if (back) return back.at / fps;
      const i = now.pieces.findIndex((p) => f < p.at + p.frames - 1e-6);
      const p = now.pieces[i < 0 ? now.pieces.length - 1 : i];
      if (!p) return 0;
      if (p.was == null) return plan.frames / fps;
      const o = plan.pieces[p.was];
      return (o.at + Math.min(o.frames, Math.max(0, f - p.at + (p.off ?? 0)))) / fps;
    },
    into(t) {
      const f = t * fps;
      const back = backs.find((b) => b.from <= f + 1e-6 && f < b.from + b.n - 1e-6);
      return back ? Math.max(0, f - back.from) / fps : null;
    },
  };
}

// ---- the board ----

const smooth = (x: number) => 3 * x * x - 2 * x ** 3;
/** An overlay's opacity at a time: straight or smooth fades inside its span. */
export function fadeAt(l: Pick<LiveLayer, 'out0' | 'out1' | 'fade'>, t: number): number {
  const f = l.fade;
  if (!f) return 1;
  const shape = (x: number) => (f.ease === 'smooth' ? smooth(x) : x);
  const long = l.out1 - Math.max(0, l.out0);
  let k = 1;
  if (f.in > 0 && l.out0 >= 0) k = Math.min(k, shape(Math.min(1, Math.max(0, (t - l.out0) / Math.min(f.in, long)))));
  if (f.out > 0) k = Math.min(k, shape(Math.min(1, Math.max(0, (l.out1 - t) / Math.min(f.out, long)))));
  return k;
}

const NS = 'http://www.w3.org/2000/svg';
let serial = 0;

export function liveBoard(plan: LivePlan, urls: LiveUrls): PlayBoard {
  const fps = rate(plan);
  const sources: PlayBoard['sources'] = {};
  for (const [name, s] of Object.entries(plan.sources)) sources[name] = { chunk: s.chunk, light: s.files.map((f) => (f ? urls.light(s.key, `light/${f}`) : '')) };
  const mine = `live${++serial}`;
  const shades = [plan.colour, ...plan.shades.map(([, , c]) => c)];
  const has = (c: Colour) => !!c.curves;
  const shade = (f: number) => {
    const k = plan.shades.findIndex(([a, b]) => a <= f && f < b) + 1;
    return has(shades[k]) ? `url(#${mine}-${k})` : '';
  };
  const [px, py, pw, ph] = pictureIn(plan);
  const base: Draw = {
    fit: plan.fit === 'crop' ? 'cover' : 'contain',
    transform: (t) => {
      const [x, y, w] = moveAt(plan.moves, Math.round(t * fps));
      const s = 1 / w;
      const [ax, ay, aw] = framingAt(plan.framing, Math.round(t * fps));
      const aside = aw === 1 && !ax && !ay ? '' : `translate(${(-ax / aw) * 100}%, ${(-ay / aw) * 100}%) scale(${1 / aw})`;
      if (s === 1) return aside;
      const at = (p: number, size: number, c: number) => (p * (1 - s) - s * size * c) * 100;
      return `${aside} translate(${at(px, pw, x)}%, ${at(py, ph, y)}%) scale(${s})`.trim();
    },
    filter: (t) => shade(Math.round(t * fps)),
    clip: plan.fit === 'crop' ? undefined : `inset(${py * 100}% ${px * 100}%)`,
  };
  const held: Draw = { ...base, held: true };
  const still = (from: number) => urls.still(plan.sources.main.key, Math.max(0, Math.round((from / fps) * 10) / 10));
  const picture = (p: LivePiece, from: number): Shot['picture'] =>
    p.finished ? { kind: 'video', source: p.finished, from: Math.max(0, from - p.start) / fps, still: still(from) } : { kind: 'video', source: 'main', from: from / fps, still: still(from) };

  const shots: Shot[] = plan.pieces.flatMap((p) => p.runs.map(([k, from, n, h]) => ({ at: (p.at + k) / fps, dur: n / fps, picture: picture(p, from), draw: h ? held : base })));
  const inserts: Insert[] = [];
  // a dissolve shows the last frames of one piece and the first of the next twice, as the render mixes them
  for (const [cut, n] of plan.dissolves) {
    const b = plan.pieces.find((p) => p.at === cut);
    const a = plan.pieces.find((p) => p.at + p.frames === cut);
    if (!a || !b) continue;
    const share = (t: number) => (Math.round(t * fps) - (cut - n) + 1) / (2 * n + 1);
    const over = { ...base, over: 0.4, optional: true };
    const last = a.runs.at(-1)!;
    inserts.push(
      { at: (cut - n) / fps, dur: n / fps, picture: picture(b, b.runs[0][1]), draw: { ...over, opacity: share } },
      { at: cut / fps, dur: n / fps, picture: picture(a, last[1] + (last[3] ? 0 : last[2] - n)), draw: { ...over, opacity: (t) => 1 - share(t) } },
    );
  }
  if (plan.pip) {
    const { corner, size, margin, offset, aspect } = plan.pip;
    const m = Math.floor(plan.width * margin);
    const [w, h] = [size, (size * plan.width) / aspect / plan.height];
    const x = corner.endsWith('right') ? 1 - w - m / plan.width : m / plan.width;
    const y = corner.startsWith('bottom') ? 1 - h - m / plan.height : m / plan.height;
    for (const p of plan.pieces) {
      const from = Math.max(0, Math.round((p.src0 + offset) * fps));
      inserts.push({ at: p.at / fps, dur: p.frames / fps, box: [x, y, w, h], picture: { kind: 'video', source: 'cam', from: from / fps }, draw: { fit: 'fill', over: 0.6, optional: true } });
    }
  }
  const layers = [...plan.layers].sort((a, b) => a.z - b.z || (a.id < b.id ? -1 : 1));
  layers.forEach((l, i) => {
    if (!l.still && !l.ready) return;
    const [f0, f1] = [Math.round(l.out0 * fps), Math.min(plan.frames, Math.round(l.out1 * fps))];
    if (f1 <= f0) return;
    if (l.file) sources[l.id] = { chunk: 1e6, light: [urls.light(l.key, `light/${l.file}`)] };
    const draw: Draw = { fit: 'fill', over: i + 1, opacity: (t) => fadeAt(l, t), optional: !l.still };
    inserts.push({ at: f0 / fps, dur: (f1 - f0) / fps, box: l.box, picture: l.still ? { kind: 'still', url: urls.light(l.key, l.still) } : { kind: 'video', source: l.id, from: 0 }, draw });
  });

  return {
    width: plan.width, height: plan.height, fps, sources, shots, inserts, exact: true, label: '', sound: soundOf(plan, urls),
    layer: (stage) => {
      const svg = document.createElementNS(NS, 'svg');
      svg.setAttribute('width', '0');
      svg.setAttribute('height', '0');
      svg.style.position = 'absolute';
      svg.innerHTML = shades.map((c, k) => (has(c) ? filterOf(`${mine}-${k}`, c) : '')).join('');
      stage.appendChild(svg);
      const plates = layers.flatMap((l, i) => {
        if (!l.plate) return [];
        const e = stage.ownerDocument.createElement('div');
        Object.assign(e.style, { position: 'absolute', inset: '0', zIndex: String(1000 + (i + 1) * 2 - 1), pointerEvents: 'none', display: 'none' });
        const blur = (l.plate.blur / plan.height) * 100;
        e.style.backdropFilter = `blur(${blur}cqh) brightness(${1 - l.plate.dim})`;
        stage.appendChild(e);
        return [{ l, e }];
      });
      const dark = stage.ownerDocument.createElement('div');
      Object.assign(dark.style, { position: 'absolute', inset: '0', zIndex: '3600', background: 'black', opacity: '0', pointerEvents: 'none' });
      stage.appendChild(dark);
      const long = plan.frames / fps;
      const letters = plan.captions && mountLetters(stage, plan.captions, fps, (key) => useFont(key, urls.font(key)));
      return {
        draw(t) {
          letters?.draw(t);
          for (const { l, e } of plates) e.style.display = t >= l.out0 - 1e-6 && t < l.out1 - 1e-6 ? '' : 'none';
          const light = Math.min(plan.fade_in > 0 ? t / plan.fade_in : 1, plan.fade_out > 0 ? (long - t) / plan.fade_out : 1);
          dark.style.opacity = String(Math.max(0, 1 - Math.max(0, light)));
        },
        destroy() {
          letters?.destroy();
          svg.remove();
          dark.remove();
          for (const { e } of plates) e.remove();
        },
      };
    },
  };
}

/** The mix where it was made for these pictures, the recorded voice where a change brought something back. */
export function soundOf(plan: LivePlan, urls: LiveUrls): SoundPiece[] {
  const fps = rate(plan);
  const { mix, voice, offset, stamp } = plan.sound;
  const out: SoundPiece[] = [];
  const add = (url: string, at: number, dur: number, from: number) => {
    const last = out.at(-1);
    if (dur <= 0) return;
    if (last && last.url === url && near(last.at + last.dur, at, 1e-3) && near(last.from + last.dur, from, 1e-3)) last.dur += dur;
    else out.push({ url, at, dur, from });
  };
  const recorded = (p: LivePiece, k: number, n: number) => voice && add(urls.light(voice, 'voice24.wav'), (p.at + k) / fps, n / fps, Math.max(0, p.src0 + offset + k / fps));
  plan.pieces.forEach((p) => {
    const at = p.was === undefined ? p.at : p.mixed;
    if (!mix || at == null) return void recorded(p, 0, p.frames);
    const url = urls.sound(mix.replace('.wav', ''), stamp);
    const off = p.off ?? 0;
    const kept = p.kept ?? p.frames;
    const [a, b] = [Math.min(p.frames, Math.max(0, -off)), Math.min(p.frames, Math.max(0, kept - off))];
    recorded(p, 0, a);
    if (b > a) add(url, (p.at + a) / fps, (b - a) / fps, (at + off + a) / fps);
    recorded(p, Math.max(a, b), p.frames - Math.max(a, b));
  });
  return out;
}

function filterOf(id: string, c: Colour): string {
  const table = (v: number[]) => `type="table" tableValues="${v.map((x) => x.toFixed(4)).join(' ')}"`;
  const [r, g, b] = c.curves!;
  const mix = c.colour ?? 1;
  return `<filter id="${id}" x="0" y="0" width="1" height="1" color-interpolation-filters="sRGB"><feComponentTransfer><feFuncR ${table(r)}/><feFuncG ${table(g)}/><feFuncB ${table(b)}/></feComponentTransfer>${Math.abs(mix - 1) > 0.02 ? `<feColorMatrix type="saturate" values="${mix}"/>` : ''}</filter>`;
}

const fonts = new Set<string>();
/** The font the finished film is drawn with, by its address; the same family name for the page's life. */
export function useFont(key: string, url: string): string {
  const family = `live-${key}`;
  if (key && !fonts.has(key) && typeof FontFace === 'function') {
    fonts.add(key);
    for (const weight of ['400', '700']) {
      const face = new FontFace(family, `url(${JSON.stringify(url)})`, { weight });
      document.fonts.add(face);
      void face.load().catch(() => fonts.delete(key));
    }
  }
  return `"${family}", Inter, sans-serif`;
}
