// The tracks under the picture (#1050): every decision of the edit in its own row, where each can be picked, moved,
// trimmed and turned off. Pure; what a drag may do is what `rushes feedback apply` can write (graphics, extra footage,
// captions and camera moves take a time and a length, a cut its edges, everything a "no").
import type { Change } from './changes';
import type { Decision } from './reviewModel';
import type { ChangeFields, ReviewPack, WordsOut } from './types';

export const TRACKS = ['Cuts', 'Camera', 'Type', 'Scenes', 'Pictures', 'Sound'] as const;
export type Track = (typeof TRACKS)[number];
export function trackOf(d: Pick<Decision, 'kind'>): Track {
  if (d.kind === 'cut' || d.kind === 'removed' || d.kind === 'trim') return 'Cuts';
  if (d.kind === 'move') return 'Camera';
  if (d.kind === 'caption') return 'Type';
  if (d.kind === 'graphic' || d.kind === 'chapter') return 'Scenes';
  return d.kind === 'sound' ? 'Sound' : 'Pictures';
}
/** Whether a decision takes another time and length: with `pack`, whether this one does (a camera move that belongs to a
 * cut and a phrase card keep theirs). */
export function timed(id: string, pack?: ReviewPack | null): boolean {
  if (!/^(graphic|broll|caption|move):/.test(id)) return false;
  if (!pack || /^(graphic|broll):/.test(id)) return true;
  return id.startsWith('move:') ? !!pack.moves?.find((m) => m.id === id)?.least : pack.captions.find((c) => c.id === id)?.word_t0 !== undefined;
}

/** Where a chosen start plays in the edit as the review has it now: on the words it was put on. */
export function startNow(pack: ReviewPack | null | undefined, id: string, fb: ChangeFields): number | undefined {
  const { time, on } = fb;
  if (time === undefined || !on || !pack) return time;
  if (on.word !== undefined) {
    const now = pack.captions.find((c) => c.id === id)?.word_t0;
    return now === undefined ? time : time - on.word + now;
  }
  // a cold open and a second recording have the same seconds once more: the one nearest to where it was put is meant
  const at = pack.cuts.filter((c) => c.src0 - 1e-3 <= on.take! && on.take! < c.src1 + 1e-3).map((c) => c.out0 + on.take! - c.src0);
  return at.sort((a, b) => Math.abs(a - time) - Math.abs(b - time))[0] ?? time;
}

/** Where a decision is with the changes that wait on it. */
export function placeNow(d: Pick<Decision, 'id' | 't0' | 't1'>, changes: Change[], pack?: ReviewPack | null): { t0: number; t1: number } {
  const fb = timed(d.id) ? changes.find((c) => c.id === d.id)?.fb : undefined;
  if (!fb) return { t0: d.t0, t1: d.t1 };
  const t0 = startNow(pack, d.id, fb) ?? d.t0;
  return { t0, t1: t0 + (fb.hold ?? d.t1 - d.t0) };
}

/** What a dragged layer holds on to: the words, the cuts and the beats of the music, in order. */
export function holds(pack: ReviewPack | null, words: WordsOut | null, beats: number[] = []): number[] {
  const all = [0, ...(pack ? [pack.runtime] : []), ...(pack?.cuts ?? []).flatMap((c) => [c.out0, c.out1]), ...(words?.words ?? []).flatMap((w) => [w[0], w[1]]), ...beats];
  return [...new Set(all.map((t) => Math.round(t * 1000) / 1000))].sort((a, b) => a - b);
}

/** The nearest hold within reach, else the time itself. */
export function snapTo(t: number, points: number[], within: number): number {
  let [lo, hi] = [0, points.length];
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (points[m] < t) lo = m + 1;
    else hi = m;
  }
  const best = [points[lo - 1], points[lo]].filter((p) => p !== undefined).sort((a, b) => Math.abs(a - t) - Math.abs(b - t))[0];
  return best !== undefined && Math.abs(best - t) <= within ? best : t;
}

export const SHORTEST = 0.5;
/** A layer dragged by `by` seconds: all of it (either end can take hold), or its end only. */
export function dragged(from: { t0: number; t1: number }, mode: 'move' | 'end', by: number, points: number[], within: number, total: number): { t0: number; t1: number } {
  const long = from.t1 - from.t0;
  if (mode === 'end') {
    const t1 = snapTo(from.t1 + by, points, within);
    return { t0: from.t0, t1: Math.min(total, Math.max(from.t0 + SHORTEST, t1)) };
  }
  const t0 = Math.min(Math.max(0, from.t0 + by), Math.max(0, total - long));
  const [a, b] = [snapTo(t0, points, within) - t0, snapTo(t0 + long, points, within) - (t0 + long)];
  const pull = a && (!b || Math.abs(a) <= Math.abs(b)) ? a : b;
  const at = Math.min(Math.max(0, t0 + pull), Math.max(0, total - long));
  return { t0: at, t1: at + long };
}
