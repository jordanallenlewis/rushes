// What the server could do the last time this browser asked. The capabilities arrive a moment after the first paint,
// and the rows that depend on one (New project and Hardware in the sidebar, parts and rows of the settings) would be drawn
// late and push everything under them down. They are drawn at once from what was seen last, and corrected by the
// answer. Only names of capabilities are kept, never a value.
import type { Capabilities } from './types';
import { readJsonPref, writeJsonPref } from './prefs';

const KEY = 'rushes.caps.seen';
/** The capabilities a row of the first paint depends on. */
export const LAYOUT_CAPS = ['new_take', 'setup', 'telemetry', 'ai_services', 'hub'] as const;
export type LayoutCap = (typeof LAYOUT_CAPS)[number];

export function capsSeen(): LayoutCap[] {
  const seen = readJsonPref<unknown>(KEY, []);
  return Array.isArray(seen) ? LAYOUT_CAPS.filter((k) => seen.includes(k)) : [];
}

export function rememberCaps(caps: Capabilities): void {
  const now = LAYOUT_CAPS.filter((k) => (caps as unknown as Record<string, unknown>)[k] === true);
  if (now.join() !== capsSeen().join()) writeJsonPref(KEY, now);
}

/** Whether to draw what depends on `key`: the server's answer once it is here, before that what it said last time. */
export function drawn(key: LayoutCap, caps: Capabilities, loaded: boolean, seen: readonly LayoutCap[]): boolean {
  return loaded ? (caps as unknown as Record<string, unknown>)[key] === true : seen.includes(key);
}

// A row that depends on more than a capability (the account: whether shared styles are switched on here) is noted
// the same way, by its name.
const ROWS = 'rushes.rows.seen';
export function rowSeen(name: string): boolean {
  const seen = readJsonPref<unknown>(ROWS, []);
  return Array.isArray(seen) && seen.includes(name);
}
export function rememberRow(name: string, shown: boolean): void {
  const seen = readJsonPref<unknown>(ROWS, []);
  const names = Array.isArray(seen) ? seen.filter((x): x is string => typeof x === 'string') : [];
  if (names.includes(name) !== shown) writeJsonPref(ROWS, shown ? [...names, name] : names.filter((x) => x !== name));
}
