// Which missing model to suggest, and when. Pure: the parts come from the readiness report of this device
// (rushes.readiness), so nothing is suggested that it cannot use or that this installation cannot download.
import { bytes } from './noticeModel';
import type { Part, Readiness } from './types';

/** What a model brings, in words for somebody who never heard its name; `line` is the short one, on the page of a video. Only these are suggested. */
const BRINGS: { id: RegExp; title: string; line: string; text: string }[] = [
  { id: /^wav2vec2-base-960h-onnx$/, title: 'Cleaner cuts between words', line: 'Cuts can be cleaner.', text: 'Rushes finds where every word starts and ends, so filler words and repeats come out cleanly.' },
  { id: /^birefnet-/, title: 'Cleaner cut-outs of people', line: 'Cut-outs of people can be cleaner.', text: 'Rushes separates a person from the background, down to the hair.' },
  { id: /^mediapipe-/, title: 'Skin smoothing that knows a face', line: 'Skin smoothing can follow your face.', text: 'Rushes finds the face and the skin, and leaves the rest of the picture alone.' },
  { id: /^video-depth-/, title: 'Blur that follows the distance', line: 'Background blur can follow the distance.', text: 'Rushes measures how far away things are, so the background blurs like through a lens.' },
  { id: /^ced-/, title: 'Rushes hears more than words', line: 'Rushes can hear more than words.', text: 'It recognises laughter, applause and music, so the cut can keep them.' },
];
/** Every edit with speech is better with it: it may be suggested before the first run. */
export const BEFORE_AN_EDIT = ['wav2vec2-base-960h-onnx'];
/** The graphics filters (PyTorch), a download of the desktop app. */
export const FILTERS = 'pytorch';
/** "Not now" holds this long. */
export const HUSH_S = 30 * 24 * 3600;

export interface Suggestion { ids: string[]; title: string; line: string; text: string; detail: string; size: number }
export type Hushed = Record<string, number>;

/**
 * The one suggestion for the models in `wanted` (the first that counts), or null. A model comes with the others its task
 * misses; when one of those cannot be downloaded here, the task would still not work and nothing is suggested.
 */
export function suggestion(report: Readiness, wanted: readonly string[], hushed: Hushed, now: number): Suggestion | null {
  if (report.job && ['waiting', 'downloading'].includes(report.job.state)) return null;
  const parts = new Map((report.parts ?? []).map((p) => [p.id, p]));
  for (const id of wanted) {
    const brings = BRINGS.find((b) => b.id.test(id));
    if (!brings || !parts.has(id) || (hushed[id] ?? 0) > now) continue;
    const task = report.tasks?.find((t) => t.state === 'missing' && t.missing.includes(id));
    const all = task?.missing.map((m) => parts.get(m));
    // the graphics filters are gigabytes and only make this faster: they are offered in Hardware, never suggested
    if (!all || all.some((p) => p?.id === FILTERS) || !all.every((p): p is Part => !!p?.download && !!p.size)) continue;
    const size = all.reduce((n, p) => n + p.size!, 0);
    return { ids: all.map((p) => p.id), title: brings.title, line: brings.line, text: brings.text, size, detail: `${bytes(size)}, free, licence ${[...new Set(all.map((p) => p.licence))].join(' and ')}. It stays on this device.` };
  }
  return null;
}

/** The marks of "Not now", without the ones that are over. */
export function hush(hushed: Hushed, ids: readonly string[], now: number): Hushed {
  const kept = Object.entries(hushed).filter(([, until]) => typeof until === 'number' && until > now);
  return { ...Object.fromEntries(kept), ...Object.fromEntries(ids.map((id) => [id, Math.round(now + HUSH_S)])) };
}
