// The style panel (#397): your house style most-important-first. Pure helpers here; the panel is
// components/StylePanel.svelte. Everything it shows comes from the CLI's own answers (style-match, profile explain,
// profile notes, profile learn, profile history), so the panel and `rushes` never disagree.
import type { ExplainRow, StyleTarget } from './types';

export type TargetStatus = 'ok' | 'high' | 'low' | 'unmeasured';

/** ok / too high / too low for one style.targets row (direction says which way the edit should move). */
export function targetStatus(t: Pick<StyleTarget, 'measured' | 'direction'>): TargetStatus {
  if (t.measured === null || t.measured === undefined) return 'unmeasured';
  if (t.direction === 'lower') return 'high';
  if (t.direction === 'higher') return 'low';
  return 'ok';
}

export const STATUS_WORDS: Record<TargetStatus, string> = { ok: 'On target', high: 'Too high', low: 'Too low', unmeasured: 'Not measured' };

/** The settings that shape the look, in plain words: the few that matter, before "All settings". */
export interface LookKey { key: string; label: string }
export interface LookGroup { id: string; label: string; keys: LookKey[] }
export const LOOK_GROUPS: LookGroup[] = [
  { id: 'pacing', label: 'Pacing', keys: [
    { key: 'cut.max_pause', label: 'Longest pause kept (s)' }, { key: 'cut.min_piece', label: 'Shortest piece (s)' },
    { key: 'cut.fillers', label: 'Filler words' } ] },
  { id: 'captions', label: 'Captions', keys: [
    { key: 'captions.mode', label: 'Captions' }, { key: 'captions.size', label: 'Size (share of the frame)' },
    { key: 'captions.bold', label: 'Bold' }, { key: 'captions.lines', label: 'Lines' },
    { key: 'captions.max_chars', label: 'Characters per line' }, { key: 'captions.position', label: 'Height on the frame' } ] },
  { id: 'zooms', label: 'Zooms and punch-ins', keys: [
    { key: 'moves.style', label: 'Camera moves' }, { key: 'moves.max_per_min', label: 'Most moves a minute' } ] },
  { id: 'sound', label: 'Music and sound effects', keys: [
    { key: 'sound.music', label: 'Music' }, { key: 'sound.music_under_db', label: 'Music under the voice (dB)' },
    { key: 'sound.sfx', label: 'Sound effects' } ] },
  { id: 'broll', label: 'B-roll', keys: [
    { key: 'broll.enabled', label: 'B-roll' }, { key: 'broll.max_per_min', label: 'Most spans a minute' } ] },
  { id: 'graphics', label: 'Graphics', keys: [
    { key: 'graphics.enabled', label: 'Graphics cards' }, { key: 'graphics.hold', label: 'Card hold (s)' } ] },
];

export interface SettingRow { key: string; label: string; value: unknown; from: string; locked: boolean }

/** `profile explain` rows as settings: `[locked]` at the end of `from` is the lock (top-level `locks`). */
export function settingRows(rows: ExplainRow[]): Map<string, SettingRow> {
  const out = new Map<string, SettingRow>();
  for (const r of rows) {
    const locked = /\s\[locked\]$/.test(r.from);
    out.set(r.key, { key: r.key, label: r.key, value: r.value, from: r.from.replace(/\s\[locked\]$/, ''), locked });
  }
  return out;
}

/** The look groups filled from the profile's settings; keys this profile does not have are left out. */
export function lookGroups(rows: Map<string, SettingRow>, groups: LookGroup[] = LOOK_GROUPS): { group: LookGroup; rows: SettingRow[] }[] {
  return groups
    .map((group) => ({ group, rows: group.keys.flatMap((k) => { const r = rows.get(k.key); return r ? [{ ...r, label: k.label }] : []; }) }))
    .filter((g) => g.rows.length > 0);
}

/** "All settings": every key whose name, value or source holds each word of the query (case-insensitive). */
export function searchSettings(rows: Iterable<SettingRow>, query: string, limit = 200): SettingRow[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const out: SettingRow[] = [];
  for (const r of rows) {
    const hay = `${r.key} ${shown(r.value)} ${r.from}`.toLowerCase();
    if (words.every((w) => hay.includes(w))) out.push(r);
    if (out.length >= limit) break;
  }
  return out;
}

/** A value as the profile file writes it (strings quoted), short enough for one line. */
export function shown(v: unknown, max = 48): string {
  const s = JSON.stringify(v) ?? String(v);
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

/** The checked rows of a proposal; every row is checked when nothing was unchecked. */
export function acceptedKeys(keys: string[], unchecked: Set<string>): string[] {
  return keys.filter((k) => !unchecked.has(k));
}
