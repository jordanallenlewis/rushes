// The start page as plain functions: what is likely wanted, read from the recording and from the person's own words.
// Whatever is found here is only ever shown as the choice that is already made; a choice of the person's own wins.
import type { StyleFacts, SubtitleChoice, TakeFile } from './types';

export type Shape = 'wide' | 'upright';
export interface StartChoices {
  fresh?: boolean;
  subtitles?: SubtitleChoice | null;
  name: string; named: 'person' | 'file' | 'folder'; style: string | null; shape: Shape | null; length: number | null; about: string; /** Which of these the page worked out, not the person. */ likely?: ('style' | 'shape' | 'length')[];
}

export const SHAPES: { id: Shape; label: string; says: string }[] = [
  { id: 'wide', label: 'Wide', says: 'For big screens' },
  { id: 'upright', label: 'Upright', says: 'For phones' },
];
export const ABOUT_MOST = 2000;

export const shapeOf = (f: StyleFacts | undefined): Shape => (Number(f?.['render.height'] ?? 0) > Number(f?.['render.width'] ?? 0) ? 'upright' : 'wide');

const VIDEO = '(?:video|film|clip|movie|cut|version|edit|trailer|teaser|summary|recap|piece|format|shape|picture|mode|size|screen)';
// "upright" is a shape beside a word for the video, or when it is all that a part of the sentence says; a piano stands upright, too
const shapeWord = (w: string) => [
  `\\b${w}\\W+(?:[\\w-]+\\W+){0,2}${VIDEO}s?\\b`, `\\b(?:${VIDEO}|it|this|that|in|everything)\\W+(?:(?:should|must|can|to|be|is|in|as|an?|the)\\W+){0,4}${w}(?=\\s*(?:$|[^\\w\\s]|and\\b|or\\b|but\\b|please\\b|for\\b|so\\b|with\\b))`,
  `(?:^|[.,;!?\\n]|\\band\\b|\\bseconds?\\b|\\bminutes?\\b)\\s*(?:please\\s+)?${w}\\s*(?=$|[.,;!?\\n]|and\\b|please\\b|for\\b|\\d)`].join('|');
const END = '(?=\\s*(?:$|[^\\w\\s]|(?:and|or|but|please|so|with|screens?)\\b))';
const UPRIGHT = new RegExp(`${shapeWord('(?:upright|vertical(?:ly)?)')}|\\bportrait (?:format|mode|video|shape|size)\\b|\\bfor (?:my |your |the |a )?(?:smart)?phones?${END}|\\bas a short(?! \\w)|\\bfor (?:[\\w-]+ )?(?:shorts|reels|stories)${END}|\\ban? (?!(?:bit|little|tad|too|very) )(?:[\\w-]+ )?short(?=\\s*(?:$|[.;!?\\n]|, please))|\\b(?:reel|story) format\\b`, 'i');
const WIDE = new RegExp(`\\bwidescreen\\b|${shapeWord('(?:wide|horizontal(?:ly)?)')}|\\blandscape (?:format|mode|video|shape)\\b|\\bfor (?:the |my )?(?:tv|television|big screen|projector)${END}`, 'i');
const NOT = /\b(not|no|never|don'?t|without|instead of|rather than)\b(?! (longer|more) than)[^.,;!?]*$/i;
const NUMBERS: Record<string, number> = { a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, fifteen: 15, twenty: 20, thirty: 30, forty: 40, 'forty-five': 45, fifty: 50, sixty: 60, ninety: 90 };
const meant = (text: string, what: RegExp): boolean => { const m = what.exec(text); return !!m && !NOT.test(text.slice(0, m.index)); };

const RATIO = /\b(?:9\s*:\s*16|16\s*:\s*9|1\s*:\s*1|4\s*:\s*5)\b/gi;
const POSITION = /\b(?:at|from|until|after|before|between|by|time|starts?|ends?)\s*$/i;
const DAY = /^\s*(?:[ap]\.?m\b|o'clock|in the (?:morning|afternoon|evening))/i;

/** The shape somebody asked for in their own words, or null when they did not, or asked for both. */
export function shapeInWords(text: string): Shape | null {
  if (/\b(upright|vertical)\W+(and|or)\W+(an? )?(wide|horizontal)\b|\b(wide|horizontal)\W+(and|or)\W+(an? )?(upright|vertical)\b/i.test(text)) return null;
  let up = meant(text, UPRIGHT), wide = meant(text, WIDE);
  for (const m of text.matchAll(RATIO)) {
    const lead = text.slice(0, m.index);
    if (NOT.test(lead) || POSITION.test(lead) || DAY.test(text.slice(m.index + m[0].length))) continue;
    up ||= m[0].startsWith('9');
    wide ||= m[0].startsWith('16');
  }
  return up === wide ? null : up ? 'upright' : 'wide';
}

// A time in a text is mostly something that happened ("we waited twenty minutes"). It is the wanted length only beside a
// word that says so, or when it is all that a part of the sentence says. What is asked for outright ("make it one minute")
// goes before what only stands beside a word for the video, and the last of those counts.
const FILM = 'video|film|clip|movie|cut|version|edit|trailer|teaser|summary|recap|story|piece|short|documentary|vlog|reel';
const SOFT = '(?:about|around|roughly|approximately|only|just|max|maximum|at|most|under|below|no|longer|than|a|an|be|to|into|of|it|for)';
const BEFORE = new RegExp(`\\b(max|maximum|most|under|than|below|${FILM}|length|last|lasts|lasting|be|to|into|is)\\W+(?:(?:of|a|an|the|with|in|that|is|and|about|around|roughly|approximately)\\W+){0,3}$`);
const AFTER = new RegExp(`^\\W{0,3}(?:long\\b|max\\b|maximum\\b|tops\\b|at most\\b|or (?:so|less|shorter)\\b|(?:[a-z]+\\W+){0,3}(?:${FILM})s?\\b)`);
const PART = /\b(first|last|after|from|cut|remove|skip|drop|at|between|until|for|every)\s+(?:out\s+)?(?:the\s+|a\s+)?(?:first\s+|last\s+)?$/;
const ASKED = new RegExp(`(?:\\b(?:make|keep(?= (?:it|this|that|to|under|at)\\b)|want|wants|need|needs|would like|give me|down)\\b(?:\\W+(?:it|this|that|the (?:${FILM})))?(?: last)?|\\b(?:turn|cut|trim|shorten|bring|edit|boil)\\b.*\\b(?:to|into))\\W+(?:${SOFT}\\W+){0,4}$`);
const THERE = new RegExp(`\\b(?:my|our|your|his|her|their|this|the|original)\\W+(?:[a-z]+\\W+)?(?:${FILM}|recording|footage|file)\\W+(?:is|was|lasts|has|runs)\\W+(?:${SOFT}\\W+){0,2}$|\\b(?:my|our|your|his|her|their|this|original)\\W+$`); // how long the recording is
const CLOCK_BEFORE = new RegExp(`\\b(?:length|duration|runtime|lasting|lasts|${FILM})\\b(?:\\s+(?:of|is|should|be|about|around|under)){0,4}[:\\s]*$`);
const CLOCK_AFTER = new RegExp(`^[\\s-]*(?:long|length|in length|in total|${FILM})\\b`);
const HAPPENS = /^\W{0,2}(?:in(?!\s+(?:length|total|all|landscape|portrait|vertical|horizontal|wide|upright))|into|later|ago|earlier|before|after|of|where|when)\b/;

/** The length somebody asked for, in seconds: "about 30 seconds", "a two minute video", "half a minute", "1:30 long". */
export function lengthInWords(text: string): number | null {
  return lengthRequest(text).seconds;
}

export function lengthRequest(text: string) {
  let unclear = false;
  const t = text.toLowerCase().replace(new RegExp(`(?:\\b(?:in|and)\\s+)?${RATIO.source}\\s*(?:and\\b)?`, 'g'), ' ');
  const found: { at: number; s: number; asked: boolean }[] = [];
  const take = (at: number, all: string, s: number, clock = false) => {
    const start = Math.max(...['.', ',', ';', '\n', '!', '?'].map((c) => t.lastIndexOf(c, at - 1))) + 1;
    const lead = t.slice(start, at); const rest = t.slice(at + all.length);
    const alone = /^\s*(?:for\s+)?(?:(?:about|around|roughly|approximately)\s+)?$/.test(lead) && /^\s*(please|thanks)?\s*([.,;!?\n]|$|for\s+(?!the\b)|in (?:landscape|portrait|vertical|horizontal|wide|upright)\b)/.test(rest);
    if (/^\s+or\s+\d/.test(rest) || /\d(?::\d\d)?\s*(?:seconds?|secs?|s|minutes?|mins?)?\s+or\s+$/.test(lead)) {
      unclear = true;
      return;
    }
    const asked = ASKED.test(lead);
    if (clock) {
      if (POSITION.test(lead) || DAY.test(rest)) return;
      if (!CLOCK_BEFORE.test(lead) && !CLOCK_AFTER.test(rest)) {
        unclear ||= alone || asked;
        return;
      }
    }
    if (NOT.test(t.slice(0, at)) || HAPPENS.test(rest) || THERE.test(lead) || (!clock && !asked && !alone && (PART.test(lead) || !(BEFORE.test(lead) || AFTER.test(rest))))) return;
    if (s >= 10 && s <= 3600) found.push({ at, s: Math.round(s), asked });
  };
  const seen: [number, number][] = []; // the pieces of "1 min 30 s" are no lengths of their own
  for (const m of t.matchAll(/(?<![:\d.,])(\d{1,2}) ?(hours?|h|minutes?|mins?|m)(?: and)? (\d{1,2})(?: ?(minutes?|mins?|m|seconds?|secs?|s)\b|(?=\s*(?:$|[.,;!?\n]|long\b|max\b)))/g)) {
    const big = m[2][0] === 'h' ? 3600 : 60, small = (m[4] ?? (big > 60 ? 'm' : 's'))[0] === 's' ? 1 : 60;
    if (big > small) { take(m.index, m[0], Number(m[1]) * big + Number(m[3]) * small); seen.push([m.index, m.index + m[0].length]); }
  }
  for (const m of t.matchAll(/\bhalf a minute\b/g)) take(m.index, m[0], 30);
  for (const m of t.matchAll(/(?<![\d:])(\d{1,2}):([0-5]\d)(?![\d:])/g)) take(m.index, m[0], Number(m[1]) * 60 + Number(m[2]), true);
  const n = `(\\d+(?:[.,]\\d+)?|${Object.keys(NUMBERS).sort((a, b) => b.length - a.length).join('|')})`;
  for (const m of t.matchAll(new RegExp(`(?<![:\\d])\\b${n}[ -]?(and a half )?(seconds?|secs?|s|minutes?|mins?|hours?)\\b`, 'g'))) {
    if (seen.some(([a, b]) => m.index >= a && m.index < b)) continue;
    const many = NUMBERS[m[1]] ?? Number(m[1].replace(',', '.'));
    if (/^(a|an)$/.test(m[1]) && (/^s/.test(m[3]) || /\bhalf $/.test(t.slice(0, m.index)))) continue; // "a second camera" is no length
    take(m.index, m[0], (many + (m[2] ? 0.5 : 0)) * (/^m/.test(m[3]) ? 60 : /^h/.test(m[3]) ? 3600 : 1));
  }
  const asked = found.filter((f) => f.asked).sort((a, b) => a.at - b.at);
  if (asked.length) return { seconds: asked[asked.length - 1].s, unclear: false };
  const lengths = new Set(found.map((f) => f.s));
  return { seconds: lengths.size === 1 ? found[0].s : null, unclear: lengths.size > 1 || (!lengths.size && unclear) };
}

export interface LengthChoice { id: number; label: string; says: string; share: number }
const clock = (s: number) => (s < 60 ? `${s} sec` : s % 60 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')} min` : `${s / 60} min`);
/** The lengths worth offering for this much recording. 0: as long as it needs. A length asked for in words is one of them. */
export function lengthChoices(footage: number | null, wanted: number | null): LengthChoice[] {
  const sensible = [30, 60, 180, 600].filter((s) => !footage || s <= footage * 0.8).slice(0, 3);
  // it takes the place of the nearest one, so that the page stays where it is while somebody types
  const near = wanted && !sensible.includes(wanted) ? [...sensible].sort((a, b) => Math.abs(a - wanted) - Math.abs(b - wanted))[0] : null;
  const all = [...sensible.filter((s) => s !== near), ...(wanted && !sensible.includes(wanted) ? [wanted] : [])].sort((a, b) => a - b);
  return [{ id: 0, label: 'As needed', says: 'Rushes decides', share: 1 },
    ...all.map((s) => ({ id: s, label: clock(s), says: footage && s >= footage ? 'All of it' : 'The best parts', share: footage ? Math.min(1, Math.max(0.05, s / footage)) : 0.4 }))];
}

type Filmed = Pick<TakeFile, 'kind' | 'width' | 'height' | 'duration'>;
/** The longest recording with a picture: the one the video is made of. */
function filmed(files: Filmed[]): Filmed | null {
  const seen = files.filter((f) => f.kind === 'video' && f.width && f.height);
  return seen.length ? seen.reduce((a, b) => ((b.duration ?? 0) > (a.duration ?? 0) ? b : a)) : null;
}

/** The shape of what was filmed; null while nothing is known about its picture. */
export function shapeOfFiles(files: Filmed[]): Shape | null {
  const main = filmed(files);
  return main && (main.height! > main.width! ? 'upright' : 'wide');
}

/** How much of an upright recording (in %) a wide video would cut away; 0: nothing to say. `facts`: of the chosen style. One
 *  that shows the whole picture with bars cuts nothing, but a video of another shape than its style is always filled. */
export function cutAway(files: Filmed[], shape: Shape, facts: StyleFacts | undefined): number {
  const main = filmed(files);
  if (!main || shape !== 'wide' || main.height! <= main.width! || (shapeOf(facts) === 'wide' && facts?.['picture.fit'] !== 'crop')) return 0;
  return Math.round(100 * (1 - main.width! / main.height! / (16 / 9)));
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
