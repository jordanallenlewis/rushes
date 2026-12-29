// What a notice is, and the rules of the stack, as plain functions: which ones show, how long each stays, when two are
// the same one. The store (notices.svelte.ts) keeps them, NoticeStack.svelte draws the ones on screen and
// NoticeCentre.svelte the list.

/**
 * Three weights of one card. `note`: a short confirmation that leaves by itself. `card`: a title, one sentence, one main
 * action and a quiet "Later"; it stays until it is answered. `progress`: something that is going, updated in place.
 */
export type Weight = 'note' | 'card' | 'progress';
export type Tone = 'info' | 'ok' | 'error';

/** The kinds a person can switch off (Settings, Notices). `app` is the answer to what they just did: always shown. */
export const TOPICS = [
  { id: 'runs', label: 'Edits', about: 'One finished, stopped or needs your answer.' },
  { id: 'updates', label: 'Updates', about: 'New versions of Rushes, plugins and local models.' },
  { id: 'models', label: 'Downloads that help', about: 'A missing part would make your edit better.' },
  { id: 'devices', label: 'Devices', about: 'A paired device came or went, asks for something or gets no answer.' },
  { id: 'storage', label: 'Storage', about: 'Little space is left for the project you opened.' },
  { id: 'styles', label: 'Shared styles', about: 'A style you use has a newer version.' },
] as const;
export type Topic = (typeof TOPICS)[number]['id'] | 'app';

export interface NoticeAction { label: string; run: () => void }
export interface NoticeProgress { done: number; total: number; text: string; paused?: boolean }

export interface NoticeInput {
  /** Notices with the same key are one notice: a later one takes the place of the earlier one. */
  key?: string;
  weight?: Weight;
  tone?: Tone;
  topic?: Topic;
  title?: string;
  text: string;
  /** What to do about it, in a quieter line. */
  fix?: string;
  main?: NoticeAction;
  /** The quiet way out of a card. Closing the card (the cross, a swipe, Escape) does the same. */
  later?: NoticeAction;
  link?: { label: string; href: string };
  progress?: NoticeProgress;
  /** Only in the list: the person is already looking at what it is about. */
  quiet?: boolean;
  /** Not while something plays, and not beside another card: it can wait. */
  patient?: boolean;
}

export interface Notice extends NoticeInput {
  id: number;
  weight: Weight;
  tone: Tone;
  topic: Topic;
  /** Unix milliseconds of the last time it was said. */
  at: number;
  /** How often the same thing was said while it was still there. */
  times: number;
  /** On screen or waiting for a place; false when it is only in the list. */
  live: boolean;
  /** Leaving the screen. */
  leaving: boolean;
  /** Its main action was used. */
  answered: boolean;
  read: boolean;
}

export const MAX_SHOWN = 3;
/** The list keeps this many. */
export const MAX_KEPT = 30;

/** How long a notice stays on screen, in milliseconds; null when it waits for the person. */
export function life(n: Pick<Notice, 'weight' | 'tone' | 'main' | 'fix' | 'link'>): number | null {
  if (n.weight !== 'note') return null;
  if (n.main || n.link) return 12000;
  if (n.tone === 'error') return n.fix ? 12000 : 9000;
  return 4000;
}

const same = (a: Notice, b: NoticeInput) => (b.key || a.key ? a.key === b.key : a.tone === (b.tone ?? 'info') && a.text === b.text && a.title === b.title && a.fix === b.fix);

/** Whether a new notice puts the mark on the bell: a plain confirmation was seen when it was said. */
const marks = (n: NoticeInput) => !!n.quiet || (n.weight ?? 'note') !== 'note' || n.tone === 'error';

/** The list with `input` added or merged into the one it repeats, newest first. `off` are the topics switched off. */
export function add(list: Notice[], input: NoticeInput, id: number, now: number, off: readonly string[] = []): Notice[] {
  const before = list.find((n) => same(n, input) && (n.key !== undefined || n.live));
  const hushed = off.includes(input.topic ?? 'app') && input.tone !== 'error';
  const live = !input.quiet && !hushed;
  const next: Notice = {
    ...input,
    id: before?.id ?? id,
    weight: input.weight ?? 'note', tone: input.tone ?? 'info', topic: input.topic ?? 'app',
    at: now, times: before && !before.key ? before.times + 1 : 1,
    live, leaving: false, answered: false,
    read: hushed || !marks(input),
  };
  // one that changes in place keeps its place while it is on screen; anything else is the newest
  if (before?.live && live && before.key) return list.map((n) => (n === before ? { ...next, at: before.at, read: next.read || before.read } : n));
  const all = [next, ...list.filter((n) => n !== before)];
  // what still waits for an answer is never dropped from the list
  return all.filter((n, i) => i < MAX_KEPT || n.live);
}

/** The notices on screen, newest first. `playing`: something plays now. */
export function shown(list: Notice[], room = MAX_SHOWN, playing = false): Notice[] {
  const other = list.some((n) => n.live && !n.leaving && !n.patient && n.weight !== 'note');
  const able = list.filter((n) => n.live && (n.leaving || !n.patient || !(playing || other)));
  let left = Math.max(1, Math.min(room, MAX_SHOWN));
  return able.filter((n) => n.leaving || left-- > 0);
}

/** Confirmations that found no place: they are not said late, only kept in the list. */
export function crowdedOut(list: Notice[], room = MAX_SHOWN, playing = false): Notice[] {
  const on = shown(list, room, playing);
  return list.filter((n) => n.live && !n.leaving && n.weight === 'note' && !on.includes(n));
}

/** Where each card stands: the distance from the top of the stack, from the heights of the ones above it. */
export function places(cards: Pick<Notice, 'id' | 'leaving'>[], heights: Record<number, number>, gap: number): Record<number, number> {
  const at: Record<number, number> = {};
  let y = 0;
  for (const c of cards) {
    at[c.id] = y;
    if (!c.leaving) y += (heights[c.id] ?? 0) + gap;
  }
  return at;
}

/** How many cards fit above `limit` pixels, at least one. */
export function fits(cards: Pick<Notice, 'id' | 'leaving'>[], heights: Record<number, number>, gap: number, limit: number): number {
  let y = 0;
  let n = 0;
  for (const c of cards) {
    if (c.leaving) continue;
    y += (n ? gap : 0) + (heights[c.id] ?? 0);
    if (n && y > limit) break;
    n++;
  }
  return Math.max(1, n);
}

/** What a finished swipe does: far enough or fast enough to the right closes the card. */
export const swiped = (dx: number, velocity: number): boolean => dx > 96 || (dx > 24 && velocity > 0.5);

/** The words a screen reader says. Progress is said when it starts and ends, not on the way. */
export function spoken(n: Pick<Notice, 'title' | 'text' | 'fix' | 'progress' | 'weight'>): string {
  return [n.title, n.text, n.fix].filter(Boolean).map((s) => (/[.!?…]$/.test(s!) ? s : `${s}.`)).join(' ');
}

export function howFar(p: NoticeProgress): number | null {
  return p.total > 0 ? Math.min(1, Math.max(0, p.done / p.total)) : null;
}

/** "120 of 340 MB": both in the unit of the whole. */
export function ofBytes(done: number, total: number): string {
  if (!(total > 0)) return done > 0 ? `${Math.round(done / 1e6)} MB` : '';
  return total >= 1e9 ? `${(done / 1e9).toFixed(1)} of ${(total / 1e9).toFixed(1)} GB` : `${Math.round(done / 1e6)} of ${Math.max(1, Math.round(total / 1e6))} MB`;
}
export const bytes = (n: number): string => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`);
