// The style panel (#397): your house style most-important-first. Pure helpers here; the panel is
// components/StylePanel.svelte. Everything it shows comes from the CLI's own answers (style-match, profile explain,
// profile notes, profile learn, profile history), so the panel and `rushes` never disagree.
import { JOIN_LOOK } from './joins';
import type { ExplainRow, JoinStyle, NoteRow, RuleEdit, StyleNotes, StyleTarget } from './types';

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
    { key: 'broll.enabled', label: 'Extra clips over the voice' }, { key: 'broll.max_per_min', label: 'Most extra clips a minute' } ] },
  { id: 'graphics', label: 'Graphics', keys: [
    { key: 'graphics.enabled', label: 'Graphics cards' }, { key: 'graphics.hold', label: 'Card hold (s)' } ] },
  { id: 'transitions', label: 'Transitions', keys: [
    { key: 'transitions.cut', label: 'At cuts' }, { key: 'transitions.chapter', label: 'At the start of a chapter' },
    { key: 'transitions.broll_in', label: 'Into extra clips' }, { key: 'transitions.broll_out', label: 'Out of extra clips' },
    { key: 'transitions.layout', label: 'Between you and your screen' }, { key: 'transitions.bumper', label: 'At the intro and outro' } ] },
];

export const LOOK_KEYS = LOOK_GROUPS.flatMap((g) => g.keys.map((k) => k.key));

type NumberEdit = Extract<RuleEdit, { kind: 'number' }>;
/** A number as the page shows it: 0.0593 of the frame is 64 px. */
export function inUnit(v: unknown, e: NumberEdit): string {
  if (typeof v !== 'number') return '';
  const shown = e.offset + e.scale * (e.stands ?? v);
  return String(e.step >= 1 && Math.abs(e.scale) !== 1 ? Math.round(shown) : Math.round(shown * 100) / 100);
}
/** The value for what was typed, inside what the setting allows; null for no number. */
export function fromShown(text: string, e: NumberEdit): number | null {
  const n = Number(text.replace(',', '.'));
  if (!text.trim() || !Number.isFinite(n)) return null;
  const v = Math.max(e.min ?? -Infinity, Math.min(e.max ?? Infinity, (n - e.offset) / e.scale));
  return e.whole ? Math.round(v) : Math.round(v * 1e6) / 1e6;
}

export interface SettingRow { key: string; label: string; about: string; value: unknown; from: string; locked: boolean }

/** `profile explain` rows as settings: `[locked]` at the end of `from` is the lock (top-level `locks`). */
export function settingRows(rows: ExplainRow[]): Map<string, SettingRow> {
  const out = new Map<string, SettingRow>();
  for (const r of rows) {
    const locked = /\s\[locked\]$/.test(r.from);
    out.set(r.key, { key: r.key, label: r.label || r.key, about: r.about ?? '', value: r.value, from: r.from.replace(/\s\[locked\]$/, ''), locked });
  }
  return out;
}

/** The look groups filled from the profile's settings; keys this profile does not have are left out. */
export function lookGroups(rows: Map<string, SettingRow>, groups: LookGroup[] = LOOK_GROUPS): { group: LookGroup; rows: SettingRow[] }[] {
  return groups
    .map((group) => ({ group, rows: group.keys.flatMap((k) => { const r = rows.get(k.key); return r ? [{ ...r, label: k.label }] : []; }) }))
    .filter((g) => g.rows.length > 0);
}

/** "All settings": every key whose name, meaning, value or source holds each word of the query (case-insensitive). */
export function searchSettings(rows: Iterable<SettingRow>, query: string, limit = 200): SettingRow[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const out: SettingRow[] = [];
  for (const r of rows) {
    const hay = `${r.key} ${r.label} ${r.about} ${shown(r.value)} ${r.from}`.toLowerCase();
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

/** How a kind of transition looks is the only setting whose value is an object of its own: {style, duration_s}, or {}. */
const isLook = (v: unknown): v is { style?: JoinStyle; duration_s?: number } =>
  typeof v === 'object' && v !== null && !Array.isArray(v) && Object.keys(v).every((k) => k === 'style' || k === 'duration_s');

/** A value in plain words, for a person who never opens the profile file: on / off, no quotes, no 1.10000001. */
export function plainValue(v: unknown): string {
  if (typeof v === 'boolean') return v ? 'on' : 'off';
  if (typeof v === 'number') return String(Math.round(v * 1000) / 1000);
  if (typeof v === 'string') return v ? v.replace(/_/g, ' ') : 'none';
  if (v === null || v === undefined) return 'not set';
  if (isLook(v)) {
    const look = v.style ? (JOIN_LOOK[v.style] ?? v.style).toLowerCase() : '';
    const long = v.duration_s && v.style !== 'none' ? `${Math.round(v.duration_s * 100) / 100} s` : '';
    return [look, long].filter(Boolean).join(', ') || 'left to Rushes';
  }
  return shown(v);
}

/** Checked at first: only what the notes say outright. What the AI suggested is for the person to check. */
export const checkedAtFirst = (rows: NoteRow[]): Set<string> => new Set(rows.filter((r) => r.sure ?? r.source !== 'model').map((r) => r.key));

/** What to say about how the AI did, and what to do next; '' when there is nothing to say. */
export function aiNote(notes: Pick<StyleNotes, 'ai'>): string {
  const ai = notes.ai;
  if (!ai) return '';
  if (ai.state === 'off') return 'No AI service is on, so Rushes matched only the wishes it knows itself. Turn one on in Settings, under AI services.';
  const said = ai.message ? `${ai.message.charAt(0).toUpperCase()}${ai.message.slice(1)}.` : '';
  return ai.state === 'failed' ? `${said} Try again, or use fewer and shorter wishes.` : said;
}

/** The heading over the wishes that set nothing. Only when the AI looked at every wish is it known that no setting fits. */
export function notSetTitle(notes: Pick<StyleNotes, 'ai'>): string {
  const ai = notes.ai;
  return !ai || ((ai.state === 'used' || ai.state === 'unused') && !ai.message) ? 'Not set, no sure match. Look in All settings' : 'Not set, no match found. Look in All settings';
}
