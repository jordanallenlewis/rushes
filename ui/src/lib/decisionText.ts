// Plain-words rendering of the agent's decision records. The raw keys and ids stay available for the details
// disclosure; the card itself speaks in sentences a person can act on.

import table from '../../../src/rushes/data/cut-reasons.json';

const clock = (secs: number): string => `${Math.floor(secs / 60)}:${String(Math.floor(secs % 60)).padStart(2, '0')}`;

type Loose = Record<string, unknown>;
const isObj = (v: unknown): v is Loose => typeof v === 'object' && v !== null && !Array.isArray(v);

/** A short sentence for a chosen option, or null when there is nothing better than the recorded text. */
export function plainChoice(message: string, chosen: unknown): string | null {
  if (message === 'word trim' && Array.isArray(chosen)) return '“' + chosen.join(' ').replace(/[\s,.;:]+$/, '') + '”';
  if (!isObj(chosen)) return null;
  const at = message.match(/at (\d+(?:\.\d+)?)\s?s/)?.[1];
  if (chosen.kind === 'punch-in' && typeof chosen.scale1 === 'number') {
    return `Zoom in to ${Math.round(chosen.scale1 * 100)}%${at ? ` at ${clock(Number(at))}` : ''}`;
  }
  return null;
}

/** A turned-down option as a person would say it: "scale 1" is no zoom at all. */
export function plainRejected(label: string): string {
  if (/^scale\s*1(\.0+)?$/i.test(label.trim())) return 'No zoom';
  return label;
}

const TRIM_WHAT: Record<string, string> = { repeat: 'repeated ', false_start: 'false start ', 'false-start': 'false start ' };
// The same ordered table as the cut stage and both reports, including reasons in older packs.
const aliases: Record<string, string> = table.aliases;
const kinds = Object.keys(table.cut) as (keyof typeof table.cut)[];
export function cutKind(reasons: string[]) {
  const codes = reasons.map(r => r.startsWith('left over from a removed sentence:') ? 'leftover' : (aliases[r] ?? r));
  return kinds.find(k => codes.includes(k)) ?? 'unknown';
}
export const isCutReason = (s: string): boolean => Object.values(table.cut).includes(s);
export const plainReasons = (reasons: string[], why?: string | null): string =>
  why && isCutReason(why) ? why : table.cut[cutKind(reasons)];

/** Keep codes still drive vetoes and feedback. Never print a code from an unfamiliar run. */
export function plainTrim(t: { reason?: string; text: string; action: string; why?: string | null }): string {
  const quote = `“${t.text.replace(/[\s,.;:]+$/, '')}”`;
  if (t.action === 'cut') return `${plainReasons([t.reason ?? ''], t.why)} · ${quote}`;
  const what = `Kept ${TRIM_WHAT[t.reason ?? ''] ?? ''}${quote}`;
  const kept: Record<string, string> = table.keep;
  return t.why ? `${what}: ${Object.hasOwn(kept, t.why) ? kept[t.why] : kept.unknown}` : what;
}

const OVERLAY: Record<string, string> = { chapterstrip: 'The name of the chapter, for a few seconds', scenes: 'A drawing of what is explained', spokentype: 'The spoken words in large type', camoverlay: 'Your camera in a corner', graphics: 'A graphics card', captions: 'Words on the picture', broll: 'Extra picture over the speech' };
export const plainOverlay = (owner: string): string => OVERLAY[owner] ?? `Added by the ${owner.replace(/_/g, ' ')} step`;

const OVERLAY_NAME: Record<string, string> = { chapterstrip: 'Chapter name', scenes: 'Drawn scene', spokentype: 'Large words', camoverlay: 'Camera picture' };
export const overlayName = (kind: string): string => OVERLAY_NAME[kind] ?? `${kind.charAt(0).toUpperCase()}${kind.slice(1).replace(/[-_]+/g, ' ')} overlay`;
