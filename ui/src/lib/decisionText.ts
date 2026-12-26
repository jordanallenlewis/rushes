// Plain-words rendering of the agent's decision records. The raw keys and ids stay available for the details
// disclosure; the card itself speaks in sentences a person can act on. Why something was cut is not said here: the review
// pack brings that sentence along (`says`, src/rushes/why_cut.py), the same for every place.

const clock = (secs: number): string => `${Math.floor(secs / 60)}:${String(Math.floor(secs % 60)).padStart(2, '0')}`;

type Loose = Record<string, unknown>;
const isObj = (v: unknown): v is Loose => typeof v === 'object' && v !== null && !Array.isArray(v);

/** A short sentence for a chosen option, or null when there is nothing better than the recorded text. */
export function plainChoice(message: string, chosen: unknown): string | null {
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

const OVERLAY: Record<string, string> = { chapterstrip: 'The name of the chapter, for a few seconds', scenes: 'A drawing of what is explained', spokentype: 'The spoken words in large type', camoverlay: 'Your camera in a corner', graphics: 'A graphics card', captions: 'Words on the picture', broll: 'Extra picture over the speech' };
export const plainOverlay = (owner: string): string => OVERLAY[owner] ?? `Added by the ${owner.replace(/_/g, ' ')} step`;

const OVERLAY_NAME: Record<string, string> = { chapterstrip: 'Chapter name', scenes: 'Drawn scene', spokentype: 'Large words', camoverlay: 'Camera picture' };
export const overlayName = (kind: string): string => OVERLAY_NAME[kind] ?? `${kind.charAt(0).toUpperCase()}${kind.slice(1).replace(/[-_]+/g, ' ')} overlay`;
