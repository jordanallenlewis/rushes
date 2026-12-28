// Subtitles in the picture: automatic, on or off (src/rushes/subtitles.py).
import type { Change } from './changes';
import type { LegacyCaptions, StyleFacts, Subtitles } from './types';

export const SUBTITLES: { id: Subtitles; label: string; says: string }[] = [
  { id: 'auto', label: 'Automatic', says: 'In Shorts and other upright videos.' },
  { id: 'on', label: 'On', says: 'In the video and in its Shorts.' },
  { id: 'off', label: 'Off', says: 'Hidden in the video and its Shorts. File settings stay the same.' },
];
const KEY = 'captions.subtitles', PARTS = 'captions.subtitle_parts';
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

/** The changes that wait for Apply, with this choice in them; none when the video has it already. */
export function choose(changes: Change[], now: Subtitles, next: Subtitles, hasParts = false): Change[] {
  const rest = changes.filter((c) => !c.profile || !(KEY in c.profile || PARTS in c.profile));
  const label = `Subtitles ${next === 'auto' ? 'automatic' : next}`;
  return next === now && !hasParts ? rest : [...rest, { id: SUBTITLES_ID, profile: { [KEY]: next }, stage: 'captions', label }];
}
export const waiting = (changes: Change[]): Subtitles | undefined => changes.map((c) => c.profile?.[KEY]).filter(Boolean).pop() as Subtitles | undefined;

/** What the chat proposes about them beside what waits already (`rushes.subtitles.beside`): a part does not take back
 *  another part or the choice for the rest; a choice for the whole video takes back the parts. */
export function besideWaiting(old: Change[], got: Change[]): { old: Change[]; got: Change[] } {
  for (const c of got) {
    const parts = c.profile?.[PARTS] as unknown[] | undefined;
    if (parts?.length) {
      const had = old.flatMap((o) => (o.profile?.[PARTS] as unknown[] | undefined) ?? []);
      const same = (a: unknown) => parts.some((b) => JSON.stringify(a) === JSON.stringify(b));
      const before = old.find((o) => o.profile && PARTS in o.profile);
      const choice = waiting(old);
      c.profile = { ...c.profile, [PARTS]: [...had.filter((a) => !same(a)), ...parts], ...(choice ? { [KEY]: choice } : {}) };
      if (before && had.length) c.label = `${before.label}; ${c.label}`;
      old = old.filter((o) => !(o.profile && (PARTS in o.profile || KEY in o.profile)) );
      if (choice && !before) c.label = `Subtitles ${choice === 'auto' ? 'automatic' : choice}; ${c.label}`;
    } else if (c.profile && KEY in c.profile) old = old.filter((o) => !(o.profile && (PARTS in o.profile || KEY in o.profile)));
  }
  return { old, got };
}
