// Subtitles in the picture: automatic, on or off (src/rushes/subtitles.py).
import type { Change } from './changes';
import type { LegacyCaptions, StyleFacts, Subtitles } from './types';

export const SUBTITLES: { id: Subtitles; label: string; says: string }[] = [
  { id: 'auto', label: 'Automatic', says: 'In Shorts and other upright videos.' },
  { id: 'on', label: 'On', says: 'In the video and in its Shorts.' },
  { id: 'off', label: 'Off', says: 'Hidden in the video and its Shorts. File settings stay the same.' },
];
const KEY = 'captions.subtitles', MODE = 'captions.mode', BURN = 'captions.burn';
export const SUBTITLES_ID = `profile:${KEY}`;

const upright = (f: StyleFacts) => Number(f['render.height'] ?? 0) > Number(f['render.width'] ?? 0);

export function legacyCaptions(f?: StyleFacts): LegacyCaptions | undefined {
  if (!f || (f[KEY] && f[KEY] !== 'as_set') || !('captions.burn' in f || 'captions.mode' in f)) return;
  return f['captions.mode'] === 'off' ? 'off' : f['captions.burn'] === false ? 'shorts' : 'on';
}

/** What a style does about them. One that says nothing about the choice shows what its caption settings come to. */
export function subtitlesOf(f: StyleFacts | undefined): Subtitles {
  const said = f?.[KEY];
  if (said === 'auto' || said === 'on' || said === 'off') return said;
  const legacy = legacyCaptions(f);
  return legacy === 'shorts' ? (f && upright(f) ? 'off' : 'auto') : legacy ?? 'auto';
}

/** The facts of a style with the shape and the subtitles chosen for one video, for its drawing. */
export function withSubtitles(f: StyleFacts, choice: Subtitles): StyleFacts {
  return { ...f, 'captions.subtitles': choice, 'captions.burn': choice === 'auto' ? upright(f) : choice === 'on', ...(f['captions.mode'] === 'off' ? { 'captions.mode': 'running' } : {}) };
}

/** The older controls displaced by a new setting, as in rushes.subtitles.replaces. */
export function replaces(key: string): string[] {
  return key === KEY ? [MODE, BURN] : key === MODE || key === BURN ? [KEY] : [];
}

export function besideWaiting(old: Change[], got: Change[]): { old: Change[]; got: Change[] } {
  const gone = new Set(got.flatMap((c) => Object.keys(c.profile ?? {}).flatMap((k) => [k, ...replaces(k)])));
  const kept = old.flatMap((c) => {
    if (!c.profile || !Object.keys(c.profile).some((k) => gone.has(k))) return [c];
    const profile = Object.fromEntries(Object.entries(c.profile).filter(([k]) => !gone.has(k)));
    const [first] = Object.keys(profile);
    return first ? [{ ...c, id: `profile:${first}`, profile }] : [];
  });
  return { old: kept, got };
}

export function choose(changes: Change[], now: Subtitles, next: Subtitles, legacy = false): Change[] {
  const label = `Subtitles ${next === 'auto' ? 'automatic' : next}`;
  const { old, got } = besideWaiting(changes, [{ id: SUBTITLES_ID, profile: { [KEY]: next }, stage: 'captions', label }]);
  return next === now && !legacy ? old : [...old, ...got];
}
export const waiting = (changes: Change[]): Subtitles | undefined => changes.map((c) => c.profile?.[KEY]).filter(Boolean).pop() as Subtitles | undefined;
