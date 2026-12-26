// Which passage a first and a last sentence make, by the server's rule (src/rushes/shorts_choice.py). Pure.
import type { ShortChoice, ShortPlace } from './types';

export interface Passage { t0: number; t1: number; first: ShortPlace; last: ShortPlace }
/** A line that opens the video plays twice: the shorter passage counts, and `first` and `last` say where it plays. Null
 *  when the last one comes first. */
export function passage(places: ShortPlace[], from: number, to: number): Passage | null {
  let best: Passage | null = null;
  for (const a of places) for (const b of places) {
    if (a.id !== from || b.id !== to || a.t0 > b.t0 || (from === to && a !== b)) continue;
    if (!best || b.t1 - a.t0 < best.t1 - best.t0) best = { t0: a.t0, t1: b.t1, first: a, last: b };
  }
  return best;
}
export const inside = (p: ShortPlace, w: { t0?: number; t1?: number } | null): boolean => w?.t0 != null && w.t1 != null && p.t0 >= w.t0 && p.t1 <= w.t1;
export const ranges = (chosen: ShortChoice[]): { from: number; to: number }[] => chosen.map(({ from, to }) => ({ from, to }));
/** The first and the last words of a passage, for its row. */
export function saidIn(c: ShortChoice, most = 90): string {
  const text = (c.text ?? '').trim();
  return text.length > most ? `${text.slice(0, most).replace(/\s+\S*$/, '')}…` : text;
}
