// What the timeline flags on its own, from data the run already wrote (the words and the edit): pauses that run
// long, and joins that will read as a jump. Pure; no new engine work.
import type { EdlPiece } from './types';

export interface Flags {
  /** Output-time spans with no speech for longer than a listener expects. */
  pauses: { t0: number; t1: number }[];
  /** Output times of joins where little was taken out of one shot: the picture jumps. */
  jumps: number[];
}

/** A silence between two words longer than this is flagged. */
export const LONG_PAUSE_S = 1.2;
/** A join that drops less than this from the same recording reads as a jump cut. */
export const JUMP_UNDER_S = 1.5;

export function flags(pieces: EdlPiece[], words: [number, number, string][] | null | undefined): Flags {
  const pauses: Flags['pauses'] = [];
  const w = words ?? [];
  for (let i = 1; i < w.length; i++) {
    const gap = w[i][0] - w[i - 1][1];
    if (gap >= LONG_PAUSE_S) pauses.push({ t0: w[i - 1][1], t1: w[i][0] });
  }
  const jumps: number[] = [];
  for (let i = 1; i < pieces.length; i++) {
    const a = pieces[i - 1];
    const b = pieces[i];
    const dropped = b.src0 - a.src1;
    if (a.rush === b.rush && dropped > 0.04 && dropped < JUMP_UNDER_S) jumps.push(b.out0);
  }
  return { pauses, jumps };
}

/** How much of the video the detail timeline shows at first: all of a short one, else about half, 10 to 60 s. */
export function defaultSpan(duration: number): number {
  if (!(duration > 0)) return 1;
  if (duration <= 12) return duration;
  return Math.min(duration, Math.min(60, Math.max(10, duration / 2)));
}

/**
 * The detail window for a playhead time. The window slides with the playhead so that the playhead sits at the same
 * fraction across the detail as across the whole video: one line can then cross the overview and the detail.
 */
export function windowAt(t: number, duration: number, span: number): { t0: number; t1: number } {
  const dur = Math.max(duration, 0.001);
  const s = Math.min(dur, Math.max(0.001, span));
  const t0 = Math.min(dur - s, Math.max(0, Math.min(dur, Math.max(0, t)) * (1 - s / dur)));
  return { t0, t1: t0 + s };
}
