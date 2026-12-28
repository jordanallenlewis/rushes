// Each tab keeps its own unsaved work for this studio address. Only recover a different tab's
// work if it closed the project or stopped answering. Never put the person's words in cookies.
import type { Feedback, FeedbackDecision } from './types';

const PARTS = ['unsaved', 'typing', 'undecided'] as const;
export type Part = typeof PARTS[number];
interface Kept { at: number; open: boolean; value: unknown }
const KEEP_MS = 30 * 24 * 60 * 60 * 1000; // after a month nobody comes back for it
const LOST_MS = 5 * 60 * 1000; // a tab that ended without a word (a crash); one in the background still says so once a minute
const start = (part: Part, take: string, profile: string) => `rushes.${part}.${take}/${profile}#`;

const alive = (id: string) => `rushes.tab.${id}`;
const inUse = (id: string) => Date.now() - Number(localStorage.getItem(alive(id)) ?? 0) < LOST_MS;
let here = '';
/** This tab's own name: the same after a reload, another one in a new tab. A tab opened from this one, or a copy of it,
 *  starts with a copy of its storage: a name that is in use is not taken. */
function tab(): string {
  try {
    const mine = sessionStorage.getItem('rushes.tab');
    if (mine && mine === here) return here;
    const reload = (performance.getEntriesByType?.('navigation')[0] as PerformanceNavigationTiming | undefined)?.type === 'reload';
    const used = !!mine && !reload && inUse(mine);
    here = mine && !used ? mine : Math.random().toString(36).slice(2, 10);
    sessionStorage.setItem('rushes.tab', here);
    localStorage.setItem(alive(here), String(Date.now()));
  } catch {
    here ||= Math.random().toString(36).slice(2, 10); // private mode: until the page closes
  }
  return here;
}
/** A crash skips pagehide. Ask other tabs to refresh their timestamps before reading any drafts. */
export async function watchTab(): Promise<() => void> {
  const ping = 'rushes.tabs?';
  const say = () => { try { localStorage.setItem(alive(tab()), String(Date.now())); } catch { /* private mode */ } };
  const bye = () => { try { localStorage.removeItem(alive(tab())); } catch { /* private mode */ } };
  const answer = (e: StorageEvent) => { if (e.key === ping) say(); };
  say();
  addEventListener('storage', answer);
  addEventListener('pagehide', bye);
  addEventListener('pageshow', say);
  const timer = setInterval(say, 60_000);
  try {
    const others = keys(alive('')).filter(k => k !== alive(here)).map(k => [k, localStorage.getItem(k)] as const);
    if (others.length) {
      localStorage.setItem(ping, Math.random().toString());
      await new Promise(done => setTimeout(done, 300));
      for (const [key, stamp] of others) if (localStorage.getItem(key) === stamp) localStorage.removeItem(key);
    }
  } catch { /* private mode */ }
  return () => {
    removeEventListener('storage', answer);
    removeEventListener('pagehide', bye);
    removeEventListener('pageshow', say);
    clearInterval(timer);
  };
}
function read(key: string): Kept | null {
  try {
    const kept = JSON.parse(localStorage.getItem(key) ?? 'null') as Kept | null;
    return kept && typeof kept.at === 'number' && kept.value && Date.now() - kept.at < KEEP_MS ? kept : null;
  } catch {
    return null; // private mode, or not ours
  }
}
function write(key: string, kept: Kept | null): boolean {
  try {
    if (kept) localStorage.setItem(key, JSON.stringify(kept));
    else localStorage.removeItem(key);
    return true;
  } catch {
    return false; // private mode or no room
  }
}
function keys(prefix: string): string[] {
  try { return Object.keys(localStorage).filter((k) => k.startsWith(prefix)); } catch { return []; }
}

// Remove the old copies only after the new one is in storage.
const moving = new Map<string, string[]>();
const legacy = (take: string, profile: string) => `rushes.unsaved.${take}.${profile}`;

/** This tab and any closed or crashed tabs, oldest first. */
export function takeKept<T>(part: Part, take: string, profile: string): T[] {
  const prefix = start(part, take, profile);
  const own = prefix + tab();
  const left: Kept[] = [];
  const old: string[] = [];
  for (const key of keys(prefix)) {
    const kept = read(key);
    if (!kept) write(key, null);
    else if (key === own || !kept.open || !inUse(key.slice(prefix.length))) {
      left.push(kept);
      if (key !== own) old.push(key);
    }
  }
  moving.set(own, old);
  const values = left.sort((a, b) => a.at - b.at).map(k => k.value as T);
  if (part === 'unsaved') {
    try {
      const draft = JSON.parse(sessionStorage.getItem(legacy(take, profile)) ?? 'null');
      if (draft?.file && typeof draft.base === 'string') values.unshift([draft] as T);
    } catch { /* private mode or broken draft */ }
  }
  return values;
}

export function writeKept(part: Part, take: string, profile: string, value: unknown): void {
  const now = Date.now();
  const key = start(part, take, profile) + tab();
  if (!write(key, value ? { at: now, open: true, value } : null)) return;
  for (const old of moving.get(key) ?? []) write(old, null);
  moving.delete(key);
  if (part === 'unsaved') {
    try { sessionStorage.removeItem(legacy(take, profile)); } catch { /* private mode */ }
  }
}

/** This tab still has the project open, or lets go of it (it closes, or goes to another one). */
export function markKept(take: string, profile: string, open: boolean): void {
  for (const part of PARTS) {
    const key = start(part, take, profile) + tab();
    const kept = read(key);
    if (kept && kept.open !== open) write(key, { ...kept, open });
  }
}

/** A project that is gone takes its unsaved words along: a new one of the same name starts empty. Undo brings both back. */
const gone = new Map<string, [string, Kept][]>();
export function dropKept(take: string, profile: string): void {
  const had: [string, Kept][] = [];
  for (const key of PARTS.flatMap((part) => keys(start(part, take, profile)))) {
    const kept = read(key);
    if (kept) had.push([key, { ...kept, open: false }]);
    write(key, null);
  }
  gone.set(`${take}/${profile}`, had);
}
export function bringKept(take: string, profile: string): void {
  for (const [key, kept] of gone.get(`${take}/${profile}`) ?? []) if (!read(key)) write(key, kept);
  gone.delete(`${take}/${profile}`);
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** `now` plus what `mine` changed against `base`: the unsaved choices, on a file that somebody saved in the meantime.
 *  Both sides stay; where both changed one decision or one value, the unsaved one counts (`clashes` says how many). */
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
  // the same answer, and theirs says why: nothing to choose between
  const told = Object.fromEntries((now.decisions ?? []).filter((d) => d.note).map((d) => [d.id, d]));
  const unsaved = (mine.decisions ?? []).map((d) => { const t = told[d.id]; return t && !d.note && same(answered(t), answered(d)) ? t : d; });
  const byId = (f: Feedback) => Object.fromEntries((f.decisions ?? []).map((d) => [d.id, d])) as Record<string, FeedbackDecision>;
  const lines = (f: Feedback) => (f.text ?? '').split('\n').filter(Boolean);
  const text = rows(lines(base), lines(mine), lines(now)).join('\n');
  const profile = keyed(base.profile ?? {}, mine.profile ?? {}, now.profile ?? {});
  return {
    schema: 'rushes.feedback/1',
    decisions: Object.values(keyed(byId(base), byId({ ...mine, decisions: unsaved }), byId(now))),
    notes: rows(base.notes ?? [], mine.notes ?? [], now.notes ?? []).sort((a, b) => a.t - b.t),
    ...(text ? { text } : {}),
    ...(Object.keys(profile).length ? { profile } : {}),
  };
}

/** A decision without who saw which version of it, and without its reason. */
const answered = (d: FeedbackDecision | undefined) => d && { ...d, note: undefined, rev: undefined };
/** How many decisions and values both sides changed since `base`, and differently (an answer taken back is a change too). */
export function clashes(base: Feedback, mine: Feedback, now: Feedback): number {
  const of = (f: Feedback) => ({ ...Object.fromEntries((f.decisions ?? []).map((d) => [d.id, answered(d)])), ...Object.fromEntries(Object.entries(f.profile ?? {}).map(([k, v]) => [`profile ${k}`, v])) }) as Record<string, unknown>;
  const [b, m, n] = [of(base), of(mine), of(now)];
  return [...new Set([...Object.keys(b), ...Object.keys(m), ...Object.keys(n)])].filter((k) => !same(b[k], m[k]) && !same(b[k], n[k]) && !same(m[k], n[k])).length;
}
