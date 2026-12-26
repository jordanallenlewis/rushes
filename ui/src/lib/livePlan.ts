// The planned edit as the player shows it before it is rendered (#1050). `GET /live` gives the render's own plan in
// output frames (src/rushes/serve/live_plan.py); `changed` puts what the person has changed on top of it, and
// `liveBoard` turns the result into something lib/boardPlayer.ts can play. Pure, so a change shows at once.
//
// Invariants:
// - `moveAt` is `Seg.at` + `rect` of src/rushes/render/camera.py; both run the cases of tests/fixtures/live_moves.json.
// - A caption or a camera move somebody placed is worked out anew from what the step itself laid it out from
//   (`captions.lay`, `camera`), as the step does: lib/captionRules.ts, lib/cameraRules.ts, tests/fixtures/player_rules.json.
// - What only the update can work out is said (`later`, `notShown`), never left out in silence.
// - What a change does to the length moves everything after it, and what belongs to a removed piece goes with it.
// - Restoring a sentence pauses a move already in place. A move placed across it afterwards keeps its timing.
import type { Insert, PlayBoard, Shot, SoundPiece, Draw } from './boardPlayer';
import { UNPLACED, type Change } from './changes';
import { arrangeable, marginFor, placeBox } from './arrange';
import { even, us6 } from './captionRules';
import { ease, layMoves, moveAt, sameMove, scaleAt, segmentsOf, type CameraLay, type LiveMove, type MoveAsk, type Placed } from './cameraRules';
import { captionAt, layLetters, type NewCut } from './liveCaptions';
import { mountLetters, retext, type Letter, type Letters } from './letters';
import { captionWithout, stretches } from './words';
import { startNow } from './tracks';
import type { Box, CaptionEntry, CutEntry, ChangeFields, DirectionAnswer, MoveEntry, ReviewPack } from './types';

export { fitSpan, moveAt, type LiveMove } from './cameraRules';
export interface Colour { curves?: number[][]; colour?: number }
/** `runs`: [offset in the piece, first frame of the recording, frames, held]. */
export interface LivePiece {
  at: number; frames: number; start: number; src0: number; src1: number; runs: [number, number, number, boolean][]; finished?: string;
  /** Set by `changed`: which planned piece it is (null: brought back), and how many of its first frames are cut off. */
  was?: number | null; off?: number;
  /** Set by `changed`: the line the video opens on, a copy of one that plays again later. */
  opening?: boolean;
  /** With `was`: where it lies in the mix that was made of the plan, and for how many frames. */
  mixed?: number; kept?: number;
  /** Frames its recorded sound starts and ends after its picture (negative: before), where a join is split. */
  sound0?: number; sound1?: number;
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
  pieces: LivePiece[]; colour: Colour; shades: [number, number, Colour][]; /** The same over the whole recording, in its own frames, each colour once: for what comes back. */ scenes?: { colours: Colour[]; spans: [number, number, number][] }; moves: LiveMove[]; /** What the moves were laid out from. */ camera?: CameraLay | null; framing?: LiveFraming[]; dissolves: [number, number][]; layers: LiveLayer[];
  captions: Letters | null; sound: { mix: string | null; voice: string | null; offset: number; stamp: string };
  fade_in: number; fade_out: number; intro: [number, number] | null;
  pip: { corner: string; size: number; margin: number; offset: number; aspect: number } | null;
  /** Beats of the music under the edit, seconds of the plan. */
  beats?: number[];
  stamps: Record<string, string>; ready: Record<string, boolean>; stand_ins: { id: string; say: string; ready: boolean }[]; making: number;
  /** Set by `changed`: what only the update can work out, in sentences. */
  later?: string[];
}
export interface Waiting {
  id: string; kind: 'review' | 'chat'; say: string; state: 'waiting' | 'applied' | 'refused'; why: string | null; result: unknown;
  /** When the server took it, seconds on its clock. */
  at?: number;
  /** chat: what the message was read as. */
  changes?: DirectionAnswer['changes'];
}
export type LiveAnswer = ({ state: 'none' } | { state: 'ready'; same: true; rev: string; making: number } | (LivePlan & { same?: undefined })) & { waiting: Waiting[] };
export interface LiveUrls { light(key: string, path: string): string; still(key: string, at: number): string; sound(name: string, stamp: string): string; font(key: string): string }

export const rate = (p: Pick<LivePlan, 'fps'>) => p.fps[0] / p.fps[1];

// ---- the camera ----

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
  const head = even((src0 - p.src0) * fps);
  const frames = Math.max(1, even((src1 - src0) * fps)); // as the cut counts them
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

/** Which row of `edits.json` a camera move of the review is: its kind and its take time. */
const rowOf = (m: MoveEntry) => { const key = m.key as [string, string, number]; return { kind: String(key[0]), t: Number(key[2]) / 1000 }; };
/** The changes of a camera move as rows of `edits.json`, on top of those that are there: `_map` of src/rushes/feedback.py. */
function askedMoves(lay: CameraLay, pack: ReviewPack, changes: Change[]): MoveAsk[] {
  let out = lay.asks;
  for (const m of pack.moves ?? []) {
    const fb = changes.find((c) => c.id === m.id && !c.action)?.fb;
    if (!fb) continue;
    const at = rowOf(m);
    const now: MoveAsk = { ...(out.find((a) => sameMove(a, at)) ?? {}), ...at };
    const { centre, scale } = (fb.params ?? {}) as { centre?: [number, number]; scale?: number };
    if (centre) now.centre = centre;
    if (scale !== undefined) now.scale = scale;
    if (m.least !== undefined) {
      const at = takeOf(pack, fb);
      if (at !== undefined) {
        now.time = even(at * 1000) / 1000;
        if (m.long !== undefined) now.hold = m.out1 - m.out0; // it lasts as long as it is seen
      }
      if (fb.hold !== undefined) now.hold = fb.hold;
    }
    out = [...out.filter((a) => !sameMove(a, at)), now];
  }
  return [...out].sort((a, b) => a.t - b.t);
}
/** The second of the recording a start was put on: `_take_of` of src/rushes/feedback.py. */
function takeOf(pack: ReviewPack, fb: ChangeFields): number | undefined {
  if (fb.time === undefined) return undefined;
  const take = fb.on?.take;
  if (take !== undefined) return pack.cuts.some((c) => c.src0 - 1e-3 <= take && take < c.src1 + 1e-3) ? take : undefined;
  const cut = pack.cuts.find((c) => c.out0 <= fb.time! && fb.time! < c.out1);
  return cut && cut.src0 + fb.time - cut.out0;
}
/** What a start lies on in the edit it is chosen in (`placed` of src/rushes/feedback.py). */
export function liesOn(pack: ReviewPack, id: string, time: number): Pick<ChangeFields, 'on'> {
  if (id.startsWith('caption:')) {
    const word = pack.captions.find((c) => c.id === id)?.word_t0;
    return word === undefined ? {} : { on: { word } };
  }
  const take = /^(move|broll):/.test(id) ? takeOf(pack, { time }) : undefined;
  return take === undefined ? {} : { on: { take: us6(take) } };
}
const isMove = (id: string) => id.startsWith('move:');

/** Where a caption or a camera move lands when it is dragged there: between the captions beside it, or clear of the other
 * moves. Seconds of the plan; `keeps`: all of it moves, so it stops at a neighbour instead of getting shorter, where there
 * is room. It is tried out with the rules the update uses, so what is shown is what comes. */
export function lands(pack: ReviewPack, plan: LivePlan | null, id: string, to: { t0: number; t1: number }, keeps: boolean, changes: Change[]): { t0: number; t1: number } {
  const fps = pack.out_fps;
  const now: CaptionEntry | MoveEntry | undefined = pack.captions.find((c) => c.id === id) ?? pack.moves?.find((m) => m.id === id);
  if (!now || !plan) return to;
  const old = changes.find((c) => c.id === id);
  const others = changes.filter((c) => c.id !== id);
  const spot = (t0: number, t1: number): [number, number] | null => {
    const mine: Change = { id, label: '', fb: { ...old?.fb, time: t0, on: undefined, hold: t1 - t0 } };
    if (!isMove(id)) return plan.captions?.lay ? captionAt(plan.captions, pack, [...others, mine], id) : null;
    if (!plan.camera) return null;
    const m = layMoves(plan.camera, askedMoves(plan.camera, pack, [...others, mine]), plan.pieces, plan.frames, rate(plan)).find((x) => x.id && (x.id === (now as MoveEntry).ref || x.id === id));
    return m ? [m.f0, m.f1] : null;
  };
  const long = Math.round(to.t1 * fps) - Math.round(to.t0 * fps);
  let got = spot(to.t0, to.t1);
  if (!got) return to;
  if (keeps && got[1] - got[0] < long && got[1] - long >= 0) {
    const whole = spot((got[1] - long) / fps, got[1] / fps);
    const was = Math.round(('t0' in now ? now.t0 : now.out0) * fps);
    if (whole && whole[1] - whole[0] === long && (!isMove(id) || whole[0] !== was)) got = whole; // between two that touch it, it starts later and gets shorter
  }
  return { t0: got[0] / fps, t1: got[1] / fps };
}

export interface Votes { [id: string]: { action: string } | undefined }
interface Listed { id: string; out0: number; out1: number }

/** The sounds a value for the whole video turns off, by how their ids start: the player leaves them out like a "no" to each. */
const OFF: Record<string, [string, unknown]> = { 'sound.music': ['music:', 'none'], 'sound.ambience': ['ambience:', 'none'], 'sound.sfx': ['sfx:', 'off'] };
const turnedOff = (changes: Change[], id: string) => changes.some((c) => Object.entries(c.profile ?? {}).some(([k, v]) => !!OFF[k] && id.startsWith(OFF[k][0]) && v === OFF[k][1]));
/** What a value for the whole video sets of the camera picture: drawn like a drag of it. */
const CAMERA_KEYS = ['camoverlay.corner', 'camoverlay.size'];
/** A change nothing on the picture stands for: the player cannot draw it, only the update shows it. */
function undrawn(c: Change, sound: { id: string }[], captions: boolean, camera: boolean): boolean {
  if (Object.entries(c.profile ?? {}).some(([k, v]) => !(k === 'captions.position' && captions) && !(CAMERA_KEYS.includes(k) && v !== 'auto' && camera) && !(OFF[k]?.[1] === v && sound.some((x) => x.id.startsWith(OFF[k][0]))))) return true;
  if (c.id.startsWith(UNPLACED)) return true;
  if (!c.fb && !c.action) return false; // a note
  if (/^(chapter|cold_open|intro):/.test(c.id) || (c.id.startsWith('layout:') && !c.action)) return true;
  return c.id.startsWith('overlay:') && Object.keys(c.fb?.params ?? {}).some((k) => k !== 'corner' && k !== 'size');
}

/** The plan with the person's changes on top. The same object when nothing in it changes. */
export function changed(plan: LivePlan, pack: ReviewPack | null, changes: Change[], votes: Votes): LivePlan {
  if (!pack) return plan;
  const fps = rate(plan);
  const gone = (id: string) => votes[id]?.action === 'reject' || changes.some((c) => c.id === id && c.action === 'reject');
  const of = (id: string) => changes.find((c) => c.id === id)?.fb;
  const touchedMove = (id: string) => gone(id) || !!of(id);
  const later = new Set<string>();
  /** The renderer's stretches of one move of the review, with what it stays on after it. */
  const stretchesOf = (m: Listed) => {
    const [f0, f1] = [Math.round(m.out0 * fps), Math.round(m.out1 * fps)];
    return plan.moves.filter((x) => (x.f0 >= f0 && x.f1 <= f1) || (x.f0 === f1 && x.ease === 'hold' && plan.moves.some((y) => y.f1 === f1 && y.f0 >= f0 && y.ease !== 'hold' && y.s1 === x.s0)));
  };
  let base = plan.moves;
  const movesAsked = (pack.moves ?? []).some((m) => touchedMove(m.id));
  if (movesAsked && !plan.camera) {
    const names = new Map<LiveMove, string>();
    for (const m of pack.moves ?? []) if (m.kind !== 'dissolve') for (const x of stretchesOf(m)) if (!names.has(x)) names.set(x, m.id);
    base = plan.moves.map((x) => ({ ...x, of: names.get(x) }));
  }
  let out = base === plan.moves ? plan : { ...plan, moves: base };

  // -- the cut
  const cutOf = (p: LivePiece) => pack.cuts.find((c) => near(c.src0, p.src0, 1e-3) && c.f0 === p.at);
  let touched = false;
  let pieces: LivePiece[] = [];
  const body = pack.cuts.filter((c) => !c.cold_open);
  plan.pieces.forEach((p, i) => {
    const c = cutOf(p);
    const own: LivePiece = { ...p, was: i, off: 0, mixed: p.at, kept: p.frames, ...(c?.cold_open ? { opening: true } : {}) };
    if (c && !c.cold_open && gone(c.id)) return void (touched = true);
    if (c?.cold_open) { // a "no" to the copy itself changes nothing (`_map`: the cold_open decision steers it)
      // it opens on a line of the body, and goes or loses words with it
      const line = body.filter((x) => x.sids?.some((s) => c.sids?.includes(s)));
      if (line.some((x) => gone(x.id) || of(x.id)?.words || of(x.id)?.edges)) later.add(OPENING);
      if (line.length && line.every((x) => gone(x.id))) return void (touched = true);
      const less = line.reduce((all: LivePiece[], x) => { const out = of(x.id)?.words?.out; return out && !gone(x.id) ? all.flatMap((q) => reworded(q, x, { out }, fps)) : all; }, [own]);
      if (less.length !== 1 || less[0] !== own) touched = true;
      return void pieces.push(...less);
    }
    const { edges, words } = (c && of(c.id)) ?? {};
    if (!c || !(edges || words)) return void pieces.push(own);
    touched = true;
    const long = edges ? stretch(own, ...settledEdges(pack, c, edges), fps) : own;
    pieces.push(...(words ? reworded(long, c, words, fps) : [long]));
  });
  let cutTo: NewCut | null = null;
  const lead = plan.pieces.length ? plan.pieces[0].start - plan.pieces[0].src0 * fps : 0;
  for (const r of pack.removed) {
    if (!gone(r.id)) continue; // a rejected removal is a sentence that comes back
    if (pieces.some((p) => !p.opening && p.src0 <= r.src0 && r.src1 <= p.src1)) continue;
    touched = true;
    const start = Math.max(0, Math.round(r.src0 * fps + lead));
    const frames = Math.max(1, even((r.src1 - r.src0) * fps));
    const back: LivePiece = { at: 0, frames, start, src0: r.src0, src1: r.src1, runs: [[0, start, frames, false]], was: null, off: 0 };
    const next = pieces.findIndex((p) => !p.opening && p.src0 >= r.src0);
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
    if (plan.moves.length || plan.camera?.moves.length) later.add(CAMERA);
    if (plan.captions && !plan.captions.lay && lay.pieces.some((p) => p.was == null)) later.add(WORDS);
    cutTo = { ...played(plan.pieces, lay.pieces, fps), span, runtime: us6(lay.frames / fps) };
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
  const said = changes.flatMap((c) => Object.entries(c.profile ?? {}).filter(([k, v]) => CAMERA_KEYS.includes(k) && v !== 'auto').map(([k, v]) => [k.split('.')[1], v]));
  const cameraSaid = said.length ? (Object.fromEntries(said) as Record<string, unknown>) : null;
  for (const [list, owner] of timed) {
    for (const e of list ?? []) {
      const l = layerOf(e, owner || undefined);
      if (gone(e.id)) put(l, null);
      const said = (e as { owner?: string }).owner === 'camoverlay' ? cameraSaid : null;
      const own = of(e.id);
      const fb = said ? { ...own, params: { ...said, ...own?.params } } : own;
      const cur = l && now.get(l.id);
      if (!fb || !cur) continue;
      const out0 = startNow(pack, e.id, fb) ?? cur.out0;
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
  const back = cutTo ? stretchesBack(plan, out, (p, edge) => {
    const id = p.was == null ? pack.removed.find((r) => r.src0 === p.src0)?.id : cutOf(plan.pieces[p.was])?.id;
    const c = changes.find((x) => x.id === id);
    return (edge ? c?.earlier?.[edge] : undefined) ?? c?.asked;
  }) : [];
  const pauses = new Map<string, Restored[]>();
  if (movesAsked && plan.camera) moves = cameraNow(plan, out, pack, changes, gone, cutTo, later, back, pauses);
  else if (movesAsked)
    for (const m of pack.moves ?? []) {
      if (gone(m.id)) moves = moves.filter((x) => x.of !== m.id);
      const to = of(m.id)?.params as { centre?: [number, number]; scale?: number } | undefined;
      if (!to) continue;
      const wide = Math.max(1, ...moves.filter((x) => x.of === m.id).flatMap((x) => [x.s0, x.s1]));
      const k = (s: number) => (s === wide && to.scale ? to.scale : s);
      const c = (was: [number, number], s: number): [number, number] => (s === wide && to.centre ? to.centre : was);
      moves = moves.map((x) => (x.of === m.id ? { ...x, s0: k(x.s0), s1: k(x.s1), c0: c(x.c0, x.s0), c1: c(x.c1, x.s1) } : x));
    }
  const layers = out.layers.map((l) => now.get(l.id)).filter((l): l is LiveLayer => !!l);
  const removedCovers = (pack.moves ?? []).filter((m) => m.id.startsWith('cover:') && gone(m.id));
  const dissolves = out.dissolves.filter(([f]) => !removedCovers.some((m) => Math.round(m.out0 * fps) <= f && f <= Math.round(m.out1 * fps)));

  let captions = out.captions;
  if (captions) {
    let events = captions.events;
    const line = changes.find((c) => c.profile && 'captions.position' in c.profile)?.profile?.['captions.position'] as number | undefined;
    let about = (e: Letter): CaptionEntry | undefined => pack.captions.find((x) => shift(x.t0) <= (e.t0 + e.t1) / 2 && (e.t0 + e.t1) / 2 < shift(x.t1));
    const pictures = picturesNow(plan, layers, cutTo, fps);
    if (plan.captions!.lay && (cutTo || pictures || pack.captions.some((c) => gone(c.id) || of(c.id)))) {
      const laid = layLetters(plan.captions!, pack, changes, gone, cutTo, pictures);
      events = laid.events;
      laid.later.forEach((x) => later.add(x));
      about = (e) => laid.entry.get(e);
    } else if (!plan.captions!.lay)
      for (const c of pack.captions) {
        const [t0, t1] = [shift(c.t0), shift(c.t1)];
        if (gone(c.id)) events = events.filter((e) => (e.t0 + e.t1) / 2 < t0 || (e.t0 + e.t1) / 2 >= t1);
        const text = of(c.id)?.text ?? captionWithout(pack, c, changes) ?? undefined;
        if (text === '') events = events.filter((e) => (e.t0 + e.t1) / 2 < t0 || (e.t0 + e.t1) / 2 >= t1);
        else if (text !== undefined) events = retext(events, t0, t1, text);
      }
    if (line !== undefined) {
      events = events.map((e) => {
        const dy = (line - (about(e)?.placement?.baseline ?? line)) * captions!.h;
        const down = (y: number[]) => y.map((v, i) => (i === 1 || i === 3 ? v + dy : v));
        return { ...e, spans: e.spans.map((s) => (s.tags?.pos ? { ...s, tags: { ...s.tags, pos: down(s.tags.pos) as [number, number] } } : s.tags?.move ? { ...s, tags: { ...s.tags, move: down(s.tags.move) } } : s)) };
      });
    }
    if (events !== captions.events) captions = { ...captions, events };
  }
  const beds = (pack.sound ?? []).filter((x) => /^(music|ambience):/.test(x.id));
  const hits = (pack.sound ?? []).filter((x) => x.id.startsWith('sfx:'));
  let mix = out.sound.mix;
  const silent = (x: { id: string }) => gone(x.id) || turnedOff(changes, x.id);
  if (mix === 'mix_sfx.wav' && hits.length && hits.every(silent)) mix = 'mix.wav';
  if (mix && beds.length && beds.every(silent)) mix = 'voice_bus.wav';
  if (cutTo) ({ moves, shades: out.shades } = joined(plan, { ...out, moves }, back, pauses));
  return { ...out, layers, moves, dissolves, captions, sound: { ...out.sound, mix }, ...(later.size ? { later: [...later] } : {}) };
}

/** Where the words of the plan, and those of the recording, play in a changed cut (`words_in_pieces` of timeline.py: a word
 * that is at least half in the edit is said). */
function played(old: LivePiece[], now: LivePiece[], fps: number): Pick<NewCut, 'word' | 'back'> {
  const inside = (list: LivePiece[], a: number, b: number): [number, number] | null => {
    for (const p of list) {
      const [x, y] = [Math.max(a, p.src0), Math.min(b, p.src1, us6(p.src0 + p.frames / fps))]; // a piece has whole frames
      if (b > a ? y - x + 1e-9 < (b - a) / 2 : !(p.src0 <= a && a < p.src1)) continue;
      const at = us6(p.at / fps) - p.src0;
      return [us6(at + x), us6(at + Math.max(x, y))];
    }
    return null;
  };
  return {
    word(a, b) {
      const k = old.findIndex((p) => ((a + b) / 2) * fps < p.at + p.frames);
      const o = old[k];
      if (!o) return null;
      // a word's own time has four decimals at most: found again to the last one, it falls on the frame the step puts it on
      const src = (t: number) => { const x = us6(o.src0 + t - us6(o.at / fps)); const own = Math.round(x * 1e4) / 1e4; return Math.abs(own - x) < 2.1e-6 ? own : x; };
      return inside(now.filter((p) => p.was === k), src(a), src(b));
    },
    back: (a, b) => (inside(old, a, b) ? null : inside(now, a, b)),
  };
}

/** The times the picture changes under the captions, where extra footage was moved or the cut changed; null: as planned. */
function picturesNow(plan: LivePlan, layers: LiveLayer[], cut: NewCut | null, fps: number): number[] | null {
  const pics = plan.captions?.lay?.pictures ?? [];
  const footage = plan.layers.filter((l) => l.owner === 'broll');
  const now = new Map(layers.map((l) => [l.id, l]));
  const same = footage.every((l) => { const n = now.get(l.id); return n && n.out0 === l.out0 && n.out1 === l.out1; });
  if (!pics.length || (!cut && same)) return null;
  return pics
    .flatMap((t) => {
      const edges = footage.flatMap((l): [number, number | undefined][] => { const n = now.get(l.id); return [[l.out0, n?.out0], [l.out1, n?.out1]]; });
      const own = edges.sort((a, b) => Math.abs(a[0] - t) - Math.abs(b[0] - t))[0];
      if (own && Math.abs(own[0] - t) <= 1) return own[1] === undefined ? [] : [own[1] + t - own[0]];
      const at = cut ? cut.span(even(t * fps), even(t * fps) + 1) : null;
      return cut ? (at ? [at[0] / fps] : []) : [t];
    })
    .sort((a, b) => a - b);
}

const CAMERA = 'The camera is planned again for the new cut with the update.';
const OPENING = 'The line the video opens on is chosen again with the update.';
const WORDS = 'The captions of the part that came back are added with the update.';
const CLOSE = 'The close-up beside this move can still change with the update.';
const SOFT = 'The cut beside this camera move can still be softened with the update.';
const MADE = 'This camera move evens out a cut: the update decides where it goes.';
const PATH = 'The slow camera path is planned again with the update.';
/** The camera with the changes that wait on it, on the changed cut. */
function cameraNow(plan: LivePlan, out: LivePlan, pack: ReviewPack, changes: Change[], gone: (id: string) => boolean, cut: NewCut | null, later: Set<string>, back: Restored[], pauses: Map<string, Restored[]>): LiveMove[] {
  const lay = plan.camera!;
  const [fps, span] = [rate(plan), cut?.span];
  const off = (pack.moves ?? []).filter((m) => gone(m.id));
  const asks = askedMoves(lay, pack, changes);
  const base = lay.moves.filter((m) => !off.some((o) => sameMove(rowOf(o), m)));
  // Only frames restored after this timing was chosen stop the clock of this move.
  if (back.length) for (const m of pack.moves ?? []) {
    const c = changes.find((x) => x.id === m.id);
    if (!c?.fb || (c.fb.time === undefined && c.fb.hold === undefined)) continue;
    const original = span?.(even(m.out0 * fps), even(m.out1 * fps));
    const ask = asks.find((a) => sameMove(rowOf(m), a));
    if (!original || !ask) continue;
    const when = (k: 'time' | 'hold') => c.fb![k] === undefined ? 0 : c.earlier?.[k] ?? c.asked ?? 0;
    const placed = Math.max(when('time'), when('hold'));
    // Older files have no dates. Preserve a crossing already in the picture.
    const after = back.filter((p) => p.asked === undefined ? original[0] < p.from && p.from + p.n < original[1] : placed <= p.asked);
    pauses.set(m.id, after);
    const start = ask.time === undefined ? original[0] / fps : playsAt(out, ask.time, m.out0);
    if (start === null) continue;
    const f0 = even(start * fps);
    let frames = even((ask.hold ?? m.out1 - m.out0) * fps);
    for (const p of after) if (f0 < p.from && p.from < f0 + frames) frames += p.n;
    ask.hold = frames / fps;
  }
  const rows = base.flatMap((m): Placed[] => {
    const at = span ? span(m.f0, m.f1) : [m.f0, m.f1];
    if (!at) return [];
    const path = m.path?.flatMap((q) => { const f = span ? span(q[0], q[0] + 1) : [q[0]]; return f ? [[f[0], q[1], q[2], q[3]] as typeof q] : []; });
    const hold = span && m.hold_to ? { hold_to: span(m.f0, m.hold_to)?.[1] } : {};
    return [{ ...m, f0: at[0], f1: at[1], ...hold, ...(m.path ? { path: path && path.length > 1 ? path : undefined } : {}) }];
  });
  if (off.some((m) => m.flow)) later.add(PATH);
  // the step made it after everything it planned, for a cut as it is now: there is nothing a change could be laid on
  const kept = (m: MoveEntry) => lay.moves.some((x) => sameMove(rowOf(m), x));
  if ((pack.moves ?? []).some((m) => m.kind !== 'dissolve' && !kept(m) && (off.includes(m) || changes.some((c) => c.id === m.id)))) later.add(MADE);
  const blocked = span ? lay.blocked.flatMap(([a, b]) => { const g = span(a, b); return g ? [g] : []; }) : lay.blocked;
  const cuts = span
    ? lay.cuts?.flatMap(([f, hidden]): NonNullable<CameraLay['cuts']> => {
        const [g, p] = [span(f, f + 1), out.pieces.find((x) => x.at === span(f, f + 1)?.[0])];
        return g && p ? [[g[0], hidden, us6(p.at / fps), us6((p.at + p.frames) / fps)]] : [];
      })
    : lay.cuts;
  const laid = layMoves({ ...lay, moves: rows, blocked, cuts }, asks, out.pieces, out.frames, fps);
  const names = new Map((pack.moves ?? []).map((m) => [m.ref ?? m.id, m.id]));
  const moves = laid.flatMap((m) => segmentsOf({ ...m, id: names.get(m.id) ?? m.id }));
  // what takes the whole plan again: a close-up without a clear step, and the short dissolve over a step at a cut
  const step = (list: LiveMove[], f: number) => Math.abs(scaleAt(list, f) - scaleAt(list, f - 1));
  const lost = rows.some((m) => m.close && !laid.some((x) => x.id === m.id)); // evened out, for want of that step
  if (lost || laid.some((m) => m.close && [m.f0, m.f1].some((f) => f > 0 && f < out.frames && step(moves, f) < (lay.close_step ?? 0) - 1e-6))) later.add(CLOSE);
  for (const p of out.pieces) {
    if (!p.at || blocked.some(([a, b]) => a <= p.at && p.at <= b)) continue;
    const [now, was] = [step(moves, p.at), step(out.moves, p.at)];
    if (now >= 0.055 - 1e-9 !== was >= 0.055 - 1e-9) later.add(SOFT);
  }
  return moves;
}

/** What came back looks like its neighbours (#1104): the view the camera has at the join is held through it, and it has the
 * colours of the scene it lies in. */
function joined(plan: LivePlan, now: LivePlan, back: Restored[], timed: Map<string, Restored[]>): Pick<LivePlan, 'moves' | 'shades'> {
  const moves = now.moves.map((m) => {
    const pauses = (timed.get(m.of ?? '') ?? back).filter((p) => m.f0 < p.from && p.from + p.n < m.f1);
    return pauses.length ? { ...m, pauses } : m;
  });
  let shades = [...now.shades];
  for (const { from, n, join, start } of back) {
    const [x, y, w] = moveAt(moves, join);
    const s = 1 / w;
    let free = from; // where somebody put a move there, that is what shows
    for (const [a, b] of [...now.moves.map((m): [number, number] => [m.f0, m.f1]).filter(([a, b]) => a < from + n && from < b).sort((p, q) => p[0] - q[0]), [from + n, from + n]]) {
      const c: [number, number] = [x + w / 2, y + w / 2];
      if (a > free && s > 1) moves.push({ f0: free, f1: Math.min(a, from + n), s0: s, s1: s, c0: c, c1: c, ease: 'hold' });
      free = Math.max(free, b);
    }
    // one look on both sides of the join does not go on through what is between them now
    shades = shades.flatMap(([a, b, c]) => [[a, Math.min(b, from), c], [Math.max(a, from + n), b, c]] as typeof shades).filter(([a, b]) => b > a);
    for (const [a, b, c] of plan.scenes?.spans ?? []) {
      const [lo, hi] = [Math.max(a, start), Math.min(b, start + n)];
      if (hi > lo) shades.push([from + lo - start, from + hi - start, plan.scenes!.colours[c]]);
    }
  }
  return { moves, shades };
}

/** What the changes do that is only heard or seen after the update, in short sentences; null when the player shows it all.
 * `now`: the plan with those changes on it. */
export function notShown(pack: ReviewPack | null, plan: LivePlan | null, changes: Change[], votes: Votes, now?: LivePlan | null): string | null {
  if (!pack || !plan) return null;
  const gone = (id: string) => votes[id]?.action === 'reject' || changes.some((c) => c.id === id && c.action === 'reject');
  const silent = (x: { id: string }) => gone(x.id) || turnedOff(changes, x.id);
  const some = (list: { id: string }[]) => list.some(silent) && !list.every(silent);
  const sound = pack.sound ?? [];
  const out: string[] = [];
  const effects = sound.filter((x) => x.id.startsWith('sfx:'));
  const beds = sound.filter((x) => /^(music|ambience):/.test(x.id));
  // the voice alone plays then, and the effects that stay are not in it
  const alone = plan.sound.mix === 'mix_sfx.wav' && beds.length > 0 && beds.every(silent) && effects.some((x) => !silent(x));
  if (alone || some(sound.filter((x) => /^(music|ambience):/.test(x.id))) || some(sound.filter((x) => x.id.startsWith('sfx:')))) out.push('You hear this change after the update.');
  if (changes.some((c) => undrawn(c, sound, !!plan.captions, pack.overlays.some((o) => o.owner === 'camoverlay' && !!o.box)))) out.push('This change shows after the update.');
  if (changes.some((c) => c.id.startsWith('graphic:') && c.fb?.params)) out.push('The new words of the card are drawn with the update.');
  const cut = pack.cuts.some((c) => gone(c.id) || changes.some((x) => x.id === c.id && (x.fb?.edges || x.fb?.words))) || pack.removed.some((r) => gone(r.id));
  // the cut looks for quiet around the words, and leaves them room: a few frames more or less than here
  if (pack.removed.some((r) => gone(r.id)) || changes.some((c) => c.id.startsWith('cut:') && !c.action && (c.fb?.edges || c.fb?.words))) out.push('The exact cut points are set with the update.');
  if (changes.some((c) => c.fb?.words?.back)) out.push('The word that comes back is in the captions after the update.');
  // the recording itself plays where the pieces beside it are finished: cut-out, skin, background blur
  const bare = !!now && now.pieces !== plan.pieces && plan.pieces.some((p) => p.finished) && now.pieces.some((p) => !p.finished && (p.was == null || !!plan.pieces[p.was]?.finished));
  if (bare) out.push(...plan.stand_ins.filter((x) => x.ready && PICTURE.includes(x.id)).map((x) => x.say.replace(/with the finished picture\.$/, 'with the update.')));
  out.push(...(now?.later ?? []));
  if (cut && plan.sound.mix) out.push('The music is laid under the new cut with the update.');
  return out.length ? out.join(' ') : null;
}
const PICTURE = ['matte', 'skin', 'bokeh'];

// ---- time ----

/** What the changes brought in, which has no time in the plan: `n` frames that play from `from` on, at the join `at`. */
export interface Back { at: number; from: number; n: number }
interface Restored { from: number; n: number; join: number; start: number; asked?: number }
/** The stretches that came back one by one, each with its first frame of the recording and the frame whose picture it joins: a piece that was pulled longer
 * goes on from its own edge, a sentence that was put back from the piece before it. */
function stretchesBack(plan: LivePlan, now: LivePlan, when: (p: LivePiece, edge?: string) => number | undefined): Restored[] {
  const out: Restored[] = [];
  let last: number | null = null;
  const waits: number[] = []; // at the very start there is no piece before
  for (const p of now.pieces) {
    if (p.was == null) {
      if (last === null) waits.push(out.length);
      out.push({ from: p.at, n: p.frames, join: last ?? 0, start: p.start, asked: when(p) });
      continue;
    }
    const off = p.off ?? 0;
    const [a, b] = [p.at + Math.max(0, -off), p.at + Math.min(p.frames, plan.pieces[p.was].frames - off)];
    if (b <= a) continue;
    for (const k of waits.splice(0)) out[k].join = a;
    if (a > p.at) out.push({ from: p.at, n: a - p.at, join: a, start: p.start, asked: when(p, 'edges.src0') });
    if (b < p.at + p.frames) out.push({ from: b, n: p.at + p.frames - b, join: b - 1, start: p.start + b - p.at, asked: when(p, 'edges.src1') });
    last = b - 1;
  }
  return out;
}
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
    if (!mix || at == null) {
      const [a, b] = p.was === undefined ? [p.sound0 ?? 0, p.sound1 ?? 0] : [0, 0]; // a changed piece plays its own sound
      return void recorded(p, a, p.frames - a + b);
    }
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
