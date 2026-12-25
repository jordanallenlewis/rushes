// The track under the video in Review (#1089): where it starts and ends, and the changes that move it. Pure.
import type { Change } from './changes';
import type { MusicTrack } from './types';

export const START = 'audio.music_start_s';
export const END = 'audio.music_end';
const STAGE = 'audio';

const mark = (s: number) => {
  const t = Math.round(s * 10) / 10;
  const m = Math.floor(t / 60);
  return `${m}:${(t - m * 60).toFixed(1).padStart(4, '0')}`;
};

const of = (changes: readonly Change[], key: string) => changes.find((c) => c.profile && key in c.profile)?.profile?.[key];
const put = (changes: readonly Change[], key: string, value: number | string | null, label = ''): Change[] => {
  const rest = changes.filter((c) => !(c.profile && key in c.profile));
  return value === null ? rest : [...rest, { id: `profile:${key}`, label, profile: { [key]: value }, stage: STAGE }];
};

export interface Playing { start: number; end: number; repeats: boolean; ending: boolean; waiting: boolean }

/** What plays when the changes are applied. `waiting`: the start is worked out then. `span`: the video's length. */
export function playing(track: MusicTrack, changes: readonly Change[], span: number): Playing {
  const asked = of(changes, END);
  const ending = asked === undefined ? track.own_ending : asked === 'last_sentence';
  const moved = of(changes, START);
  const start = !ending && typeof moved === 'number' ? moved : track.start;
  const repeats = !ending && start + span > track.length + 0.05;
  return { start, end: Math.min(track.length, start + span), repeats, ending, waiting: ending && !track.own_ending };
}

/** Start the track at `at`. A track that ended with its own ending no longer does: the start is the person's now. */
export function startAt(track: MusicTrack, changes: readonly Change[], at: number): Change[] {
  const v = Math.round(Math.max(0, Math.min(at, track.length)) * 100) / 100;
  const same = Math.abs(v - track.start) < 0.005;
  const next = track.own_ending ? put(changes, END, 'fade', 'let the music fade out') : put(changes, END, null);
  return put(next, START, same && !track.own_ending ? null : v, `start the music at ${mark(v)}`);
}

/** Let the video close with the track's own ending, or not. */
export function ownEnding(track: MusicTrack, changes: readonly Change[], on: boolean): Change[] {
  if (on === track.own_ending) return put(changes, END, null);
  return on
    ? put(put(changes, START, null), END, 'last_sentence', "end with the music's own ending")
    : put(changes, END, 'fade', 'let the music fade out');
}

export function says(p: Playing, length: number): string {
  if (p.waiting) return 'The start is worked out when you apply this.';
  if (p.repeats) return `Starts at ${mark(p.start)} and repeats: the track is ${mark(length)} long.`;
  return `Plays ${mark(p.start)} to ${mark(p.end)} of ${mark(length)}.`;
}
