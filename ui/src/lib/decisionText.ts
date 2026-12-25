// Plain-words rendering of the agent's decision records. The raw keys and ids stay available for the details
// disclosure; the card itself speaks in sentences a person can act on.

import { stepInSentence } from './stepNames';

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

const TRIM_WHAT: Record<string, string> = { repeat: 'repeated ', false_start: 'false start ', 'false-start': 'false start ' };
const TRIM_WHY: Record<string, string> = {
  tight: 'too close to the next word to cut cleanly',
  unaligned: 'its exact place in the sound is not known, so a cut could clip a word',
  min_trim: 'too short to be worth a cut',
  min_piece: 'cutting it would leave a piece too short to watch',
  veto: 'you asked to keep it',
  profile: 'your profile keeps these',
};
/** A word trim as one sentence: what was cut or kept, and for a kept one why. */
export function plainTrim(t: { reason?: string; text: string; action: string; why?: string | null }): string {
  const what = `${t.action === 'cut' ? 'Cut' : 'Kept'} ${TRIM_WHAT[t.reason ?? ''] ?? ''}“${t.text.replace(/[\s,.;:]+$/, '')}”`;
  if (!t.why) return what;
  return `${what}: ${TRIM_WHY[t.why] ?? t.why.replace(/_/g, ' ')}`;
}

const REMOVED_WHY: Record<string, string> = {
  retake: 'you said it again later', other_take: 'another take was chosen', filler: 'only filler words', editor: 'said to the editor, not the viewer',
  aside_to_editor: 'said to the editor, not the viewer', fragment: 'an unfinished sentence', false_start: 'a false start', tangent: 'off the topic', scan: `${stepInSentence('scan')} left it out`, 'edits.json': 'you cut it',
  storyboard: 'the approved storyboard leaves it out', length: 'left out to keep the video short', not_chosen: 'other moments were chosen', quiet: 'too quiet to count as sound', partly: 'only a part of it is in the video',
  cut_off: 'the recording cuts it off', damaged: 'the picture is damaged here', no_voice: 'no voice can be heard here', no_clean_cut: 'it could not be cut without clipping a word', unknown: 'no reason was written down',
};
export const plainReasons = (reasons: string[]): string => [...new Set(reasons.map((r) => REMOVED_WHY[r] ?? (/^not wholly inside/.test(r) ? REMOVED_WHY.unknown : r.replace(/_/g, ' '))))].join(', ');

const OVERLAY: Record<string, string> = { chapterstrip: 'The name of the chapter, for a few seconds', scenes: 'A drawing of what is explained', spokentype: 'The spoken words in large type', camoverlay: 'Your camera in a corner', graphics: 'A graphics card', captions: 'Words on the picture', broll: 'Extra picture over the speech' };
export const plainOverlay = (owner: string): string => OVERLAY[owner] ?? `Added by the ${owner.replace(/_/g, ' ')} step`;

const OVERLAY_NAME: Record<string, string> = { chapterstrip: 'Chapter name', scenes: 'Drawn scene', spokentype: 'Large words', camoverlay: 'Camera picture' };
export const overlayName = (kind: string): string => OVERLAY_NAME[kind] ?? `${kind.charAt(0).toUpperCase()}${kind.slice(1).replace(/[-_]+/g, ' ')} overlay`;
