// The start page as plain functions: what is likely wanted, read from the recording and from the person's own words.
// Whatever is found here is only ever shown as the choice that is already made; a choice of the person's own wins.
import type { StyleFacts, TakeFile } from './types';

export type Shape = 'wide' | 'upright';
export interface StartChoices { name: string; named: 'person' | 'file' | 'folder'; style: string | null; shape: Shape | null; length: number | null; about: string; /** Which of these the page worked out, not the person. */ likely?: ('style' | 'shape' | 'length')[] }

export const SHAPES: { id: Shape; label: string; says: string }[] = [
  { id: 'wide', label: 'Wide', says: 'For big screens' },
  { id: 'upright', label: 'Upright', says: 'For phones' },
];
export const ABOUT_MOST = 2000;

export const shapeOf = (f: StyleFacts | undefined): Shape => (Number(f?.['render.height'] ?? 0) > Number(f?.['render.width'] ?? 0) ? 'upright' : 'wide');

const UPRIGHT = /\b(upright|vertical(ly)?|portrait (format|mode|video|shape|size|format)|9 ?: ?16|for (my |your |the |a )?(smart)?phones?|for shorts|as a short(?! \w)|for reels|reel format|story format)\b/i;
const WIDE = /\b(wide(screen)?|landscape (format|mode|video|shape)|horizontal(ly)?|16 ?: ?9|for (the |my )?(tv|television|big screen|projector))\b/i;
const NOT = /\b(not|no|never|don'?t|without|instead of|rather than)\b(?! (longer|more) than)[^.,;!?]*$/i;
const NUMBERS: Record<string, number> = { a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, fifteen: 15, twenty: 20, thirty: 30, forty: 40, 'forty-five': 45, fifty: 50, sixty: 60, ninety: 90 };
const meant = (text: string, what: RegExp): boolean => { const m = what.exec(text); return !!m && !NOT.test(text.slice(0, m.index)); };

/** The shape somebody asked for in their own words, or null when they did not, or asked for both. */
export function shapeInWords(text: string): Shape | null {
  const up = meant(text, UPRIGHT), wide = meant(text, WIDE);
  return up === wide ? null : up ? 'upright' : 'wide';
}

// A time in a text is mostly something that happened ("we waited twenty minutes"). It is the wanted length only beside a
// word that says so, or when it is all that a part of the sentence says.
const FILM = 'video|film|clip|movie|cut|version|edit|trailer|teaser|summary|recap|story|piece|short';
const BEFORE = new RegExp(`\\b(about|around|roughly|approximately|max|maximum|most|under|than|below|${FILM}|length|last|lasts|lasting|be|to|into|is)\\W+(?:(?:of|a|an|the|with|in|that|is|about|around)\\W+){0,3}$`);
const AFTER = new RegExp(`^\\W{0,3}(?:long\\b|max\\b|maximum\\b|at most\\b|or (?:so|less|shorter)\\b|(?:[a-z]+\\W+){0,3}(?:${FILM})s?\\b)`);
const PART = /\b(first|last|after|from|cut|remove|skip|drop|at|between|until|for|every)\s+(?:out\s+)?(?:the\s+|a\s+)?(?:first\s+|last\s+)?$/;

/** The length somebody asked for, in seconds: "about 30 seconds", "a two minute video", "half a minute", "1:30 long". */
export function lengthInWords(text: string): number | null {
  const t = text.toLowerCase();
  const found: number[] = [];
  const take = (at: number, all: string, s: number) => {
    const start = Math.max(...['.', ',', ';', '\n', '!', '?'].map((c) => t.lastIndexOf(c, at - 1))) + 1;
    const lead = t.slice(start, at); const rest = t.slice(at + all.length);
    const alone = !lead.trim() && /^\s*(please|thanks)?\s*([.,;!?\n]|$)/.test(rest);
    if (NOT.test(t.slice(0, at)) || PART.test(lead) || !(alone || BEFORE.test(lead) || AFTER.test(rest))) return;
    if (s >= 10 && s <= 3600) found.push(Math.round(s));
  };
  for (const m of t.matchAll(/\bhalf a minute\b/g)) take(m.index, m[0], 30);
  for (const m of t.matchAll(/(?<![\d:])(\d{1,2}):([0-5]\d)(?![\d:])/g)) take(m.index, m[0], Number(m[1]) * 60 + Number(m[2]));
  const n = `(\\d+(?:[.,]\\d+)?|${Object.keys(NUMBERS).sort((a, b) => b.length - a.length).join('|')})`;
  for (const m of t.matchAll(new RegExp(`(?<![:\\d])\\b${n}[ -]?(and a half )?(seconds?|secs?|s|minutes?|mins?|hours?)\\b`, 'g'))) {
    const many = NUMBERS[m[1]] ?? Number(m[1].replace(',', '.'));
    if (/^(a|an)$/.test(m[1]) && (/^s/.test(m[3]) || /\bhalf $/.test(t.slice(0, m.index)))) continue; // "a second camera" is no length
    take(m.index, m[0], (many + (m[2] ? 0.5 : 0)) * (/^m/.test(m[3]) ? 60 : /^h/.test(m[3]) ? 3600 : 1));
  }
  return new Set(found).size === 1 ? found[0] : null;
}

export interface LengthChoice { id: number; label: string; says: string; share: number }
const clock = (s: number) => (s < 60 ? `${s} seconds` : s % 60 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` : s === 60 ? '1 minute' : `${s / 60} minutes`);
/** The lengths worth offering for this much recording. 0: as long as it needs. A length asked for in words is one of them. */
export function lengthChoices(footage: number | null, wanted: number | null): LengthChoice[] {
  const sensible = [30, 60, 180, 600].filter((s) => !footage || s <= footage * 0.8).slice(0, 3);
  // it takes the place of the nearest one, so that the page stays where it is while somebody types
  const near = wanted && !sensible.includes(wanted) ? [...sensible].sort((a, b) => Math.abs(a - wanted) - Math.abs(b - wanted))[0] : null;
  const all = [...sensible.filter((s) => s !== near), ...(wanted && !sensible.includes(wanted) ? [wanted] : [])].sort((a, b) => a - b);
  return [{ id: 0, label: 'As needed', says: 'Rushes decides', share: 1 },
    ...all.map((s) => ({ id: s, label: `About ${clock(s)}`, says: footage && s >= footage ? 'Longer than your recording' : 'The best parts', share: footage ? Math.min(1, Math.max(0.05, s / footage)) : 0.4 }))];
}

/** The shape of what was filmed; null while nothing is known about its picture. */
export function shapeOfFiles(files: Pick<TakeFile, 'kind' | 'width' | 'height' | 'duration'>[]): Shape | null {
  const seen = files.filter((f) => f.kind === 'video' && f.width && f.height);
  if (!seen.length) return null;
  const main = seen.reduce((a, b) => ((b.duration ?? 0) > (a.duration ?? 0) ? b : a));
  return main.height! > main.width! ? 'upright' : 'wide';
}

/** The style a recording most likely wants, from what it is: only sound, a recorded screen, else somebody talking. */
export function likelyStyle(files: Pick<TakeFile, 'name' | 'kind'>[], there: string[]): string {
  const has = (id: string) => there.includes(id);
  if (files.length && files.every((f) => f.kind === 'audio') && has('voiceover-essay')) return 'voiceover-essay';
  if (files.some((f) => f.kind === 'video' && /^(screen|bildschirm)[ ._-]?(recording|capture|cast|aufnahme|[0-9])|^screen\./i.test(f.name)) && has('screen-tutorial')) return 'screen-tutorial';
  return has('talking-head') ? 'talking-head' : (there[0] ?? 'talking-head');
}

/** "2:05", or "1:02:05": how long a recording is. */
export function longText(s: number | null | undefined): string {
  if (!s) return '';
  const n = Math.round(s); const h = Math.floor(n / 3600);
  return h ? `${h}:${String(Math.floor((n % 3600) / 60)).padStart(2, '0')}:${String(n % 60).padStart(2, '0')}` : `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}`;
}
