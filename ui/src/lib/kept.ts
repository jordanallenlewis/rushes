// What somebody decided or typed on a project and has not saved, kept by this browser until it is: after a reload, and
// in a new tab once the old one was closed. The tab's own copy comes first, so two tabs open side by side each keep
// theirs. Never a cookie: it is the person's words, and other local servers can read those (lib/prefs.ts). It belongs to
// the address of the studio, like a transfer that was cut off (lib/uploads.svelte.ts).
import type { Feedback, FeedbackDecision } from './types';

export type Part = 'unsaved' | 'typing';
const KEEP_MS = 30 * 24 * 60 * 60 * 1000; // after a month nobody comes back for it
const name = (part: Part, take: string, profile: string) => `rushes.${part}.${take}/${profile}`;
/** What this tab wrote last or took over: it never clears what another tab keeps. */
const mine = new Map<string, string>();

function read(store: () => Storage, key: string): { at: number; value: unknown; raw: string } | null {
  try {
    const raw = store().getItem(key);
    const kept = raw ? (JSON.parse(raw) as { at?: number; value?: unknown }) : null;
    return raw && kept && typeof kept.at === 'number' && kept.value && Date.now() - kept.at < KEEP_MS ? { at: kept.at, value: kept.value, raw } : null;
  } catch {
    return null; // private mode, or not ours
  }
}

export function readKept<T>(part: Part, take: string, profile: string): T | null {
  const key = name(part, take, profile);
  const kept = read(() => sessionStorage, key) ?? read(() => localStorage, key);
  if (!kept) return null;
  mine.set(key, kept.raw);
  return kept.value as T;
}

export function writeKept(part: Part, take: string, profile: string, value: unknown): void {
  const key = name(part, take, profile);
  const raw = value ? JSON.stringify({ at: Date.now(), value }) : '';
  for (const store of [() => sessionStorage, () => localStorage]) {
    try {
      if (raw) store().setItem(key, raw);
      else if (store().getItem(key) === mine.get(key)) store().removeItem(key);
    } catch {
      /* private mode, or no room: the page asks before it closes */
    }
  }
  if (raw) mine.set(key, raw);
  else mine.delete(key);
}

/** A project that is gone takes its unsaved words along: a new one of the same name starts empty. */
export function dropKept(take: string, profile: string): void {
  for (const part of ['unsaved', 'typing'] as const) {
    for (const store of [() => sessionStorage, () => localStorage]) {
      try { store().removeItem(name(part, take, profile)); } catch { /* private mode */ }
    }
  }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** `now` plus what `mine` changed against `base`: the unsaved choices, on a file that somebody saved in the meantime.
 *  Both sides stay; where both changed one decision or one value, the unsaved one counts. */
export function rebase(base: Feedback, mine: Feedback, now: Feedback): Feedback {
  function keyed<T>(b: Record<string, T>, m: Record<string, T>, n: Record<string, T>): Record<string, T> {
    const out: Record<string, T> = {};
    for (const k of new Set([...Object.keys(n), ...Object.keys(m)])) {
      const v = same(b[k], m[k]) ? n[k] : m[k];
      if (v !== undefined) out[k] = v;
    }
    return out;
  }
  function rows<T>(b: T[], m: T[], n: T[]): T[] {
    const added = m.filter((x) => !b.some((y) => same(x, y)) && !n.some((y) => same(x, y)));
    return [...n.filter((x) => m.some((y) => same(x, y)) || !b.some((y) => same(x, y))), ...added];
  }
  const byId = (f: Feedback) => Object.fromEntries((f.decisions ?? []).map((d) => [d.id, d])) as Record<string, FeedbackDecision>;
  const lines = (f: Feedback) => (f.text ?? '').split('\n').filter(Boolean);
  const text = rows(lines(base), lines(mine), lines(now)).join('\n');
  const profile = keyed(base.profile ?? {}, mine.profile ?? {}, now.profile ?? {});
  return {
    schema: 'rushes.feedback/1',
    decisions: Object.values(keyed(byId(base), byId(mine), byId(now))),
    notes: rows(base.notes ?? [], mine.notes ?? [], now.notes ?? []).sort((a, b) => a.t - b.t),
    ...(text ? { text } : {}),
    ...(Object.keys(profile).length ? { profile } : {}),
  };
}
