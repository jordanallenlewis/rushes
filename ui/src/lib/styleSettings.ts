// Everything a shared style sets, in the words people use for videos: grouped, the ones people notice first. A setting
// that only makes sense by its name is listed apart, with what it is for.
import { isTall, sayCaptionSize, sayKnown, sayLabel, sayValue } from './styleWords';
import type { StyleFacts, StyleSetting } from './types';

const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const s = (v: unknown) => (num(v) === null ? null : `${num(v)} s`);
const count = (v: unknown) => (num(v) === null ? null : `at most ${num(v)} a minute`);
const word = (map: Record<string, string>) => (v: unknown) => map[String(v)] ?? null;
const on = (yes: string, no: string) => word({ true: yes, false: no });
const colour = (v: unknown) => (typeof v === 'string' && /^#[0-9a-f]{6}$/i.test(v) ? v.toUpperCase() : null);
const text = (v: unknown) => (typeof v === 'string' && v ? v : null);
/** How far the music sits under the voice: more decibels, quieter music. */
const under = (v: unknown) => { const d = num(v); return d === null ? null : d >= 26 ? 'very quiet' : d >= 18 ? 'quiet' : d >= 13 ? 'clearly there' : 'loud'; };

/** "a little more contrast, stronger colours" from the numbers of the grade. */
function grade(v: unknown): string | null {
  if (typeof v !== 'string') return null;
  const at = Object.fromEntries(v.split(':').map((p) => p.split('=')).map(([k, x]) => [k, Number(x)]));
  const out: string[] = []; const step = (k: string, more: string, less: string, usual = 1) => { const d = (at[k] ?? usual) - usual; if (Math.abs(d) >= 0.02) out.push(`${Math.abs(d) < 0.1 ? 'a little ' : ''}${d > 0 ? more : less}`); };
  step('contrast', 'more contrast', 'less contrast'); step('saturation', 'stronger colours', 'softer colours'); step('gamma', 'brighter', 'darker'); step('brightness', 'lifted', 'dimmed', 0);
  at.green = 1 + (at.gamma_g ?? 1) - ((at.gamma_r ?? 1) + (at.gamma_b ?? 1)) / 2; step('green', 'greener', 'pinker'); if ((at.gamma_weight ?? 1) < 0.98 && out.length) out.push('gentler in bright parts');
  const warm = (at.gamma_r ?? 1) - (at.gamma_b ?? 1); if (Math.abs(warm) >= 0.02) out.push(warm > 0 ? 'warmer' : 'cooler');
  // what is too small for a word of its own is still said to be there
  if (out.length && ['contrast', 'saturation', 'gamma', 'brightness'].some((k) => { const d = Math.abs((at[k] ?? (k === 'brightness' ? 0 : 1)) - (k === 'brightness' ? 0 : 1)); return d > 0 && d < 0.02; })) out.push('small corrections');
  return out.join(', ') || null;
}
const PLACES: Record<string, string> = { shorts: 'short upright videos', reels: 'short upright videos', tiktok: 'short upright videos', youtube: 'wide videos', vimeo: 'wide videos', linkedin: 'posts at work' };
const places = (v: unknown) => (Array.isArray(v) && v.length ? [...new Set(v.map((x) => PLACES[String(x)] ?? String(x)))].join(', ') : null);
const events: Record<string, string> = { graphics: 'cards', moves: 'camera moves', transitions: 'changes of picture', moments: 'strong moments', jokes: 'jokes', scenes: 'drawn scenes', type: 'large words' };
const list = (v: unknown) => (Array.isArray(v) && v.length ? v.map((x) => events[String(x)] ?? String(x)).join(', ') : null);
const card = (v: unknown) => (v && typeof v === 'object' && 'template' in v ? ((v as { template?: unknown }).template ? `yes${num((v as { hold?: unknown }).hold) ? `, ${(v as { hold?: unknown }).hold} s` : ''}` : 'none') : null);
const CHANGES: Record<string, string> = { none: 'a plain cut', dissolve: 'a soft change', dip: 'through black', whip: 'a fast swing', zoom: 'a zoom', slide: 'slides in' };
const change = (v: unknown) => { const o = v as { style?: unknown; duration_s?: unknown } | null; const how = o && typeof o === 'object' ? CHANGES[String(o.style)] : null; return how ? `${how}${num(o!.duration_s) === null ? '' : `, ${o!.duration_s} s`}` : null; };

type Say = [group: string, what: string, how: (v: unknown) => string | null];
/** The settings that can be said in words, in the order people notice them. `''` as the name: the one of styleWords. */
const WORDS: Record<string, Say> = {
  'cut.max_pause': ['Pace', '', () => null],
  'cut.key_pause': ['Pace', '', () => null],
  'cut.fillers': ['Pace', '', () => null],
  'cut.repeats': ['Pace', '', () => null],
  'cut.false_starts': ['Pace', 'False starts', word({ remove: 'cut out', keep: 'stay in', true: 'cut out', false: 'stay in' })],
  'retakes.enabled': ['Pace', '', () => null],
  'cut.engine': ['Pace', 'Cuts by', word({ words: 'what is said', silence: 'the quiet parts', highlights: 'movement and sound, no voice needed', none: 'nothing: the recording stays whole' })],
  'cut.max_cuts_per_min': ['Pace', 'Cuts', count],
  'cut.shot_max_s': ['Pace', 'Longest shot', s],
  'cut.shot_min_s': ['Pace', 'Shortest shot', s],
  'cut.min_piece': ['Pace', 'Shortest piece', s],
  'cut.on_beat': ['Pace', 'Cuts on the beat of the music', word({ always: 'always', auto: 'when it fits', off: 'no' })],
  'cut.cold_open': ['Pace', 'Starts with a strong line from later', word({ auto: 'yes', off: 'no' })],
  'cut.lead_in': ['Pace', 'Quiet before the first word', s],
  'cut.tail': ['Pace', 'Quiet after the last word', s],
  'captions.mode': ['Captions', 'Captions', word({ off: 'none', running: 'all the way through', emphasis: 'only the words that count' })],
  'captions.burn': ['Captions', '', () => null],
  'captions.show': ['Captions', 'Shown', word({ word: 'one word at a time', cue: 'a phrase at a time' })],
  'captions.size': ['Captions', '', () => null],
  'captions.position': ['Captions', '', () => null],
  'captions.style': ['Captions', '', () => null],
  'captions.highlight': ['Captions', 'What stands out', word({ auto: 'what fits the look', spoken: 'the word being said', keywords: 'numbers and key words', both: 'the word being said and key words', none: 'nothing' })],
  'captions.animate': ['Captions', '', word({ none: 'none', fade: 'fades in', pop: 'pops in', bounce: 'bounces in', rise: 'rises in' })],
  'captions.case': ['Captions', 'Letters', word({ upper: 'all capitals', lower: 'all small', as_spoken: 'as written' })],
  'captions.max_chars': ['Captions', '', () => null],
  'captions.lines': ['Captions', '', () => null],
  'captions.bold': ['Captions', 'Bold letters', on('yes', 'no')],
  'captions.accent_numbers': ['Captions', 'Numbers stand out', on('yes', 'no')],
  'moves.style': ['Picture', '', () => null],
  'moves.max_per_min': ['Picture', 'Camera moves', count],
  'moves.flow': ['Picture', 'Slow moves while someone talks', on('yes', 'no')],
  'bokeh.enabled': ['Picture', 'Blurred background', on('yes', 'no')],
  'skin.enabled': ['Picture', 'Evens the skin', on('yes', 'no')],
  'picture.eq': ['Picture', 'Colour and light', grade],
  'picture.exposure': ['Picture', 'Evens the light', word({ off: 'no', auto: 'when it changes for long', match: 'yes, across all cuts' })],
  'picture.denoise': ['Picture', 'Takes picture noise away', word({ off: 'no', light: 'a little', medium: 'more' })],
  'picture.fit': ['Picture', 'Footage of another shape', word({ crop: 'is cropped', pad: 'gets a border', blur: 'gets a blurred border' })],
  'transitions.style': ['Picture', 'To other footage', word({ cut: 'a plain cut', dissolve: 'a soft change', material: 'a change that follows the picture' })],
  'transitions.broll_in': ['Picture', 'Into other footage', change],
  'transitions.broll_out': ['Picture', 'Back from other footage', change],
  'camoverlay.enabled': ['Picture', 'You in a corner of the screen', on('yes', 'no')],
  'camoverlay.style': ['Picture', 'Your picture in the corner', word({ cutout: 'cut out', rounded: 'round corners', circle: 'a circle' })],
  'screen.reframe': ['Picture', 'Goes closer on a screen recording', word({ off: 'no', auto: 'where the text is small', follow: 'yes, to where the work is' })],
  'layout.transition': ['Picture', 'Between you and the screen', word({ crossfade: 'a soft change', morph: 'one turns into the other' })],
  'broll.enabled': ['Extras', 'Other footage over the talking', on('yes', 'no')],
  'broll.max_per_min': ['Extras', 'Other footage', count],
  'graphics.enabled': ['Extras', 'Cards with text', on('yes', 'no')],
  'graphics.hold': ['Extras', 'A card stays', s],
  'graphics.chapter_cards': ['Extras', 'A card for each chapter', on('yes', 'no')],
  'graphics.subscribe': ['Extras', 'A card that asks to subscribe', on('yes', 'no')],
  'graphics.title_card': ['Extras', 'Title card', card],
  'graphics.lower_third': ['Extras', 'Name card', card],
  'graphics.end_card': ['Extras', 'End card', card],
  'chapters.strip': ['Extras', 'Chapter name on the picture', on('yes', 'no')],
  'sound.music': ['Sound', '', () => null],
  'sound.music_mood': ['Sound', 'Mood of the music', word({ calm: 'calm', upbeat: 'lively', warm: 'warm', focus: 'steady', auto: 'fits each part' })],
  'sound.music_under_db': ['Sound', 'Music while someone talks', under],
  'sound.music_gap_db': ['Sound', 'Music between sentences', under],
  'sound.music_where': ['Sound', 'Music plays', word({ all: 'all the way through', bookends: 'at the start and the end' })],
  'sound.sfx': ['Sound', 'Sound effects', word({ off: 'none', subtle: 'few and quiet', energetic: 'lively' })],
  'sound.sfx_max_per_min': ['Sound', 'Number of sound effects', count],
  'sound.sfx_density': ['Sound', 'How often they play', word({ sparse: 'now and then', lively: 'often', energetic: 'very often' })],
  'sound.sfx_on': ['Sound', 'Sound effects with', list],
  'sound.sfx_family': ['Sound', 'Sounds that belong together', word({ off: 'no', soft: 'yes, soft', clean: 'yes, clear', deep: 'yes, deep' })],
  'sound.ambience': ['Sound', 'Room sound in the pauses', word({ none: 'none', auto: 'yes', roomtone: 'yes, from your recording', pack: 'yes, from Rushes' })],
  'sound.beat_align': ['Sound', 'Tracks change on the beat', on('yes', 'no')],
  'audio.denoise': ['Sound', 'Takes background noise away', word({ off: 'no', auto: 'yes', afftdn: 'yes', deepfilternet: 'yes, strongly' })],
  'audio.compress': ['Sound', 'Evens loud and quiet words', on('yes', 'no')],
  'audio.target_lufs': ['Sound', 'Loudness of the video', (v) => (num(v) === null ? null : num(v)! >= -14.5 ? 'loud, as for phones' : num(v)! >= -17 ? 'normal' : 'quiet')],
  shape: ['Format', 'Shape of the picture', text],
  platforms: ['Format', 'Made for', places],
  'shorts.enabled': ['Format', '', () => null],
  'shorts.count': ['Format', '', () => null],
  'shorts.fit': ['Format', 'A short shows', word({ blur: 'the whole picture on a blurred one', reframe: 'the part that counts', crop: 'the middle', pad: 'the whole picture with borders' })],
  'thumbnails.count': ['Format', 'Thumbnails', (v) => (num(v) === null ? null : String(v))],
  'thumbnails.style': ['Format', 'Thumbnail look', word({ face: 'your face', band: 'a headline in a band', poster: 'a poster', auto: 'what fits the video' })],
  'brand_values.font': ['Colours and letters', 'Typeface', text],
  'brand_values.accent_color': ['Colours and letters', 'Main colour', colour],
  'brand_values.text_color': ['Colours and letters', 'Letters', colour],
  'brand_values.card_color': ['Colours and letters', 'Cards', colour],
  'brand_values.outline_color': ['Colours and letters', 'Edge of the letters', colour],
};
/** Which settings have words, and for which values: held against the settings Rushes has (tests/unit/style-words.test.ts). */
export const saidBy = (key: string, v: unknown): string | null => (WORDS[key] ? WORDS[key][2](v) ?? (WORDS[key][1] ? null : sayKnown(key, v)) : null);
/** One setting in Review, including keys outside the shared style list. */
export function settingChange(key: string, value: unknown): string {
  const words = key.replace(/[._]/g, ' ');
  const name = WORDS[key]?.[1] || sayLabel(key, words.charAt(0).toUpperCase() + words.slice(1));
  return `${name} ${saidBy(key, value) ?? sayValue(key, value)}`;
}
export const KEYS = Object.keys(WORDS);
const GROUPS = [...new Set(Object.values(WORDS).map(([g]) => g))];

export interface SaidSetting { key: string; what: string; value: string; swatch: string | null }
export interface FineSetting { key: string; what: string; about: string; value: string }

/** The rows of every group that has some, and the settings nobody has words for. */
export function saySettings(rows: StyleSetting[], facts: StyleFacts = {}): { groups: { name: string; rows: SaidSetting[] }[]; fine: FineSetting[] } {
  const by = new Map(rows.map((r) => [r.key, r]));
  const w = num(by.get('render.width')?.value ?? facts['render.width']), h = num(by.get('render.height')?.value ?? facts['render.height']);
  // width and height make one shape. One of them alone, without the other to be found, is listed by its own name
  const sized = !!(w && h) && rows.some((r) => r.key === 'render.width' || r.key === 'render.height');
  const all = sized ? rows.filter((r) => r.key !== 'render.width' && r.key !== 'render.height') : [...rows];
  if (sized) all.push({ key: 'shape', label: '', about: '', value: `${h! > w! ? 'upright' : h === w ? 'square' : w! / h! > 2 ? 'very wide' : 'wide'}, ${w} by ${h}`, usual: null });
  const said: (SaidSetting & { group: string })[] = []; const fine: FineSetting[] = [];
  const tall = isTall({ ...facts, ...(w && h ? { 'render.width': w, 'render.height': h } : {}) });
  for (const r of all) {
    const known = WORDS[r.key];
    const value = r.key === 'captions.size' ? sayCaptionSize(r.value, tall) : saidBy(r.key, r.value);
    if (known && value !== null) said.push({ group: known[0], key: r.key, what: known[1] || sayLabel(r.key, r.label), value, swatch: colour(r.value) });
    else fine.push({ key: r.key, what: r.label || r.key, about: r.about ?? '', value: sayValue(r.key, r.value, 400) }); // by its name, and all of it
  }
  said.sort((a, b) => KEYS.indexOf(a.key) - KEYS.indexOf(b.key));
  return { groups: GROUPS.map((name) => ({ name, rows: said.filter((x) => x.group === name).map(({ group: _g, ...x }) => x) })).filter((g) => g.rows.length), fine };
}
