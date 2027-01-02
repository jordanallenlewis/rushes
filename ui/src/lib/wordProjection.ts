// The review pack stays on its original clock until Apply. Draw the timeline on the player's changed clock.
import type { Change } from './changes';
import type { Rejection } from './cutRejection';
import { changedCut, clock, rate, type LivePiece, type LivePlan } from './livePlan';
import type { EdlPiece, Peaks, ReviewPack, WordsOut } from './types';
import { placeOf } from './words';

export interface Projection {
  duration: number;
  toPlay(t: number): number;
  toPlan(t: number): number;
  peaks: Peaks | null;
  words: WordsOut | null;
  pieces: EdlPiece[];
  join: number;
  removed: number;
}

// Before Live is available, apply the same word stretches and frame rounding to the review pack.
function fromCuts(pack: ReviewPack, changes: Change[], scope?: Rejection | null) {
  const fps = pack.out_fps || 30;
  const original = pack.cuts.map((c): LivePiece => {
    const frames = c.f1 - c.f0, start = Math.round(c.src0 * fps);
    return { at: c.f0, frames, start, src0: c.src0, src1: c.src1, runs: [[0, start, frames, false]] };
  });
  const plan = { fps: [fps, 1] as [number, number], pieces: original, frames: pack.cuts.at(-1)?.f1 ?? 0 };
  return { plan, now: changedCut(plan, pack, changes, scope) ?? plan };
}

export function projectWords(
  plan: LivePlan | null, now: LivePlan | null, changes: Change[], pack: ReviewPack | null,
  peaks: Peaks | null, words: WordsOut | null, pieces: EdlPiece[],
  scope?: Rejection | null,
): Projection | null {
  if (!pack) return null;
  const edits = changes.flatMap((change) => {
    const asked = change.fb?.words;
    if (!asked) return [];
    const cut = pack.cuts.find((c) => c.id === change.id);
    const word = cut?.words?.find((w) => asked.out?.includes(w.ref) || asked.back?.includes(w.ref));
    return cut && word ? [{ change, cut, word }] : [];
  });
  const last = edits.at(-1);
  const at = last ? last.change.t ?? placeOf(last.word, last.cut) : scope?.skipped?.[0]?.[0];
  if (at == null) return null;
  const { plan: before, now: after } = plan && now ? { plan, now } : fromCuts(pack, changes, scope);
  if (!after.pieces.length || after.pieces === before.pieces) return null;
  // An equally long restoration elsewhere can leave the total unchanged while moving the join.
  if (after.pieces.length === before.pieces.length && after.pieces.every((p, i) =>
    p.was === i && !p.off && p.frames === before.pieces[i].frames)) return null;
  const fps = rate(before);
  const duration = after.frames / fps;
  const time = clock(before, after);
  let join = time.toPlay(at);
  const projected = after.pieces.map((p): EdlPiece => {
    const cut = p.was == null ? undefined : pack.cuts[p.was];
    const old = cut ?? (p.was == null ? undefined : pieces[p.was]);
    const sids = cut?.sentences?.filter(s => s.src0 < p.src1 && p.src0 < s.src1).map(s => s.sid) ?? old?.sids;
    return { rush: old?.rush ?? 'main', sids, src0: p.src0, src1: p.src1, f0: p.at, f1: p.at + p.frames,
      out0: p.at / fps, out1: (p.at + p.frames) / fps };
  });

  // Length of this particular gap, even when other words are already out elsewhere in the edit.
  const next = after.pieces.findIndex((p) => Math.abs(p.at / fps - join) < 1e-5);
  const right = after.pieces[next], left = next < 0 ? after.pieces.at(-1) : after.pieces[next - 1];
  const originalStart = (p: LivePiece) => before.pieces[p.was!].at + (p.off ?? 0);
  const end = right?.was != null ? originalStart(right) : before.frames;
  const start = left?.was != null ? originalStart(left) + left.frames : 0;
  const removed = next >= 0 || join === duration ? Math.max(0, (end - start) / fps) : 0;

  // Sample at the new bar centres. A restored passage has no audio in the old master, so leave that part blank.
  const waveform = (p: Peaks): Peaks => {
    const bins = p.peaks.length / (p.duration || pack.runtime);
    const offset = p.from === 'source' ? 0 : pack.master_offset_s ?? 0;
    const count = Math.round(duration * bins);
    let i = 0;
    const bars = Array.from({ length: count }, (_, k): [number, number] => {
      const t = (k + 0.5) * duration / count;
      while (i + 1 < projected.length && projected[i].out1 <= t) i++;
      const part = after.pieces[i];
      const local = t - projected[i].out0;
      const old = part.was == null ? null : before.pieces[part.was];
      const src = p.from === 'source' ? part.src0 + local : old && (originalStart(part) / fps + local);
      if (src == null || (p.from !== 'source' && old && (src * fps < old.at || src * fps >= old.at + old.frames))) return [0, 0];
      return p.peaks[Math.floor((src + offset) * bins)] ?? [0, 0];
    });
    return { ...p, duration, peaks: bars };
  };
  const timed = words?.words.flatMap(([a, b, text]): WordsOut['words'] => {
    // A frame can straddle a sentence boundary. Judge the word before rounding the join.
    const mid = (a + b) / 2;
    if (scope?.skipped?.some(([start, end]) => start <= mid && mid < end)) return [];
    const from = time.toPlay(a), to = time.toPlay(b);
    return to - from > 1e-6 ? [[from, to, text]] : [];
  });
  for (const { cut, change } of edits) {
    const back = change.fb?.words?.back;
    if (!back?.length) continue;
    const was = before.pieces.findIndex((p) => p.at === cut.f0);
    for (const w of cut.words ?? []) {
      if (!back.includes(w.ref)) continue;
      const p = after.pieces.find((q) => q.was === was && q.src0 <= w.src0 && q.src1 >= w.src1);
      if (!p) continue;
      const at = p.at / fps + w.src0 - p.src0;
      if (change === last?.change && w === last.word) join = at;
      timed?.push([at, at + w.src1 - w.src0, w.text]);
    }
  }
  if (edits.some(({ change }) => change.fb?.words?.back?.length)) timed?.sort((a, b) => a[0] - b[0]);
  return { duration, ...time, join, removed, pieces: projected,
    peaks: peaks && waveform(peaks), words: words && timed ? { ...words, words: timed } : null };
}
