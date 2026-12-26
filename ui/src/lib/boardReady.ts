// "Ready for you", once per finished making of a storyboard. The time a making started tells it from every other one, so
// that is all this browser remembers: no name of a project, because other local servers can read a cookie (lib/prefs.ts).
import { readJsonPref, writeJsonPref } from './prefs';
import type { Making } from './storyboard';

const KEY = 'rushes.storyboard.ready';
const MOST = 40;

/** What to remember when this making is news: it is finished and was not announced here yet. Null: nothing to say. */
export function announce(kept: number[], making: Pick<Making, 'state' | 'started'> | null): number[] | null {
  if (making?.state !== 'done' || kept.includes(making.started)) return null;
  return [...kept, making.started].slice(-MOST);
}

let memory: number[] = []; // where nothing can be kept: until the page closes
export function readAnnounced(): number[] {
  const got = readJsonPref<unknown>(KEY, null);
  return Array.isArray(got) ? got.filter((x): x is number => typeof x === 'number') : memory;
}
export function keepAnnounced(all: number[]): void {
  memory = all;
  writeJsonPref(KEY, all);
}
