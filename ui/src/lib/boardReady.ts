// "Ready for you", once per finished making of a storyboard. What was announced is kept in this browser under take and
// profile; the time a making started tells it from every other one. Not in a cookie: other local servers can read those
// (lib/prefs.ts), and this holds the names of projects.
import type { Making } from './storyboard';

const KEY = 'rushes.storyboard.ready';
const MOST = 100;
/** Newest last: take and profile, and when the making that was announced had started. */
export type Announced = [of: string, started: number][];

/** What to remember when this making is news: it is finished and was not announced here yet. Null: nothing to say. */
export function announce(kept: Announced, take: string, profile: string, making: Pick<Making, 'state' | 'started'> | null): Announced | null {
  if (making?.state !== 'done') return null;
  const of = JSON.stringify([take, profile]);
  if (kept.some(([x, started]) => x === of && started === making.started)) return null;
  return [...kept.filter(([x]) => x !== of), [of, making.started] as Announced[number]].slice(-MOST);
}

let memory: Announced = []; // private mode: until the page closes
export function readAnnounced(): Announced {
  try {
    const got: unknown = JSON.parse(localStorage.getItem(KEY) ?? 'null');
    return Array.isArray(got) ? got.filter((x): x is Announced[number] => Array.isArray(x) && x.length === 2) : memory;
  } catch {
    return memory;
  }
}
export function keepAnnounced(all: Announced): void {
  memory = all;
  try {
    localStorage.setItem(KEY, JSON.stringify(all));
  } catch {
    /* private mode */
  }
}
