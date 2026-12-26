// The style of a profile as a few sliders. Each slider has named stops, and each stop stands for exact profile keys:
// either through the profile builder's own answers (what `rushes profile new --ask` writes), or as reviewed keys set
// beside them (what `--set key=value` takes). Pure, so the keys of every stop are unit tested against the builder.
import { LOOK_KEYS } from './styleModel';
import type { ExplainRow, KeyValue, ProfileQuestion } from './types';

export type Answers = Record<string, unknown>;
export interface Stop {
  /** The value word shown beside the slider. */
  word: string;
  /** What the video gets at this stop, in one plain sentence. */
  says: string;
  /** Builder answers this stop gives. */
  answers?: Answers;
  /** Reviewed keys this stop sets beside the answers. */
  set?: Record<string, KeyValue>;
  /** The profile keys the stop stands for, as the profile file has them. */
  keys: Record<string, KeyValue>;
}
export interface Macro {
  id: string;
  label: string;
  /** The words at the two ends of the slider. */
  ends: [string, string];
  /** `answers`: written by every Rushes. `set`: needs a server that takes reviewed keys for a profile. */
  through: 'answers' | 'set';
  stops: Stop[];
}

const pacing = (word: string, answer: string, pause: number, pre: number, post: number, cuts: number): Stop => ({
  word, says: `Pauses longer than ${pause} s are shortened.`, answers: { pacing: answer }, keys: { 'cut.max_pause': pause, 'cut.pre_roll': pre, 'cut.post_roll': post, 'cut.max_cuts_per_min': cuts },
});
const captions = (word: string, says: string, highlight: string): Stop => ({
  word, says, answers: { caption_highlight: highlight }, keys: { 'captions.highlight': highlight },
});
const set = (word: string, says: string, keys: Record<string, KeyValue>): Stop => ({ word, says, set: keys, keys });

export const MACROS: Macro[] = [
  { id: 'pacing', label: 'Pacing', ends: ['Relaxed', 'Tight'], through: 'answers', stops: [pacing('Relaxed', 'calm', 1.1, 0.35, 0.45, 8), pacing('Natural', 'natural', 0.75, 0.25, 0.32, 12), pacing('Tight', 'tight', 0.5, 0.15, 0.2, 20)] },
  { id: 'camera', label: 'Camera motion', ends: ['Still', 'Lively'], through: 'set', stops: [set('Still', 'No zooms are added.', { 'moves.style': 'off' }), set('Gentle', 'A few soft zooms where you stress something.', { 'moves.style': 'subtle' }), set('Lively', 'More and stronger zooms.', { 'moves.style': 'energetic' })] },
  { id: 'captions', label: 'Captions', ends: ['Minimal', 'Highlighted'], through: 'answers', stops: [captions('Minimal', 'Plain captions, no word stands out.', 'none'), captions('Spoken word', 'The word being said is coloured.', 'spoken'), captions('Highlighted', 'The word being said and the key words are coloured.', 'both')] },
  {
    id: 'look', label: 'Look', ends: ['As filmed', 'Blurred background'], through: 'set',
    stops: [
      set('As filmed', 'The skin and the background stay as they are.', { 'skin.enabled': false, 'bokeh.enabled': false }),
      set('Evened skin', 'Redness and uneven tone on the face are softened a little.', { 'skin.enabled': true, 'skin.strength': 0.3, 'bokeh.enabled': false }),
      set('Blurred background', 'Evened skin, and the background behind you is blurred. The colours stay as they are.', { 'skin.enabled': true, 'skin.strength': 0.3, 'matte.enabled': true, 'bokeh.enabled': true, 'bokeh.strength': 0.8 }),
    ],
  },
  {
    id: 'sound', label: 'Room sound', ends: ['Off', 'On'], through: 'answers',
    stops: [{ word: 'Off', says: 'Cut pauses are silent.', answers: { ambience: false }, keys: { 'sound.ambience': 'none' } }, { word: 'On', says: 'Quiet room sound fills the pauses, so no cut drops to silence. Your voice is cleaned either way.', answers: { ambience: true }, keys: { 'sound.ambience': 'auto' } }],
  },
  {
    id: 'graphics', label: 'Graphics', ends: ['None', 'All cards'], through: 'set',
    stops: [
      set('None', 'No cards are drawn on the video.', { 'graphics.enabled': false }),
      set('Chapters', 'A card at the start of each chapter.', { 'graphics.enabled': true, 'graphics.chapter_cards': true, 'graphics.link_cards': false, 'graphics.subscribe': false }),
      set('All cards', 'Chapter cards, a card when you mention a link, and a subscribe animation.', { 'graphics.enabled': true, 'graphics.chapter_cards': true, 'graphics.link_cards': true, 'graphics.subscribe': true }),
    ],
  },
];

/** A profile being edited: the builder's answers (its name and base among them) and the reviewed keys set beside them. */
export interface ProfileDraft {
  answers: Answers;
  set: Record<string, KeyValue>;
}

/** The builder's own defaults: what `rushes profile new --ask` writes when every question is left as it is. */
export function defaultAnswers(questions: ProfileQuestion[]): Answers {
  return Object.fromEntries(questions.map((q) => [q.id, q.default]));
}

const same = (a: unknown, b: unknown): boolean => a === b;
/** Every profile key a slider can write, in the order its stops name them. */
export const macroKeys = (macro: Macro): string[] => [...new Set(macro.stops.flatMap((s) => Object.keys(s.keys)))];
/** The stop a draft is on; null for a `set` slider nobody moved (the base profile's own value applies). */
export function stopOf(macro: Macro, draft: ProfileDraft): number | null {
  const at = macro.stops.findIndex((s) =>
    Object.entries(s.answers ?? {}).every(([k, v]) => same(draft.answers[k], v)) && Object.entries(s.set ?? {}).every(([k, v]) => same(draft.set[k], v)));
  return at < 0 ? null : at;
}

/** The draft with a slider moved to a stop; null clears a `set` slider (its keys are no longer written). */
export function moveTo(macro: Macro, draft: ProfileDraft, stop: number | null): ProfileDraft {
  // a value typed for one of the slider's keys goes with the move: the slider says what is written again
  const keys = new Set(macroKeys(macro));
  const rest = Object.fromEntries(Object.entries(draft.set).filter(([k]) => !keys.has(k)));
  if (stop === null) return macro.through === 'set' ? { answers: draft.answers, set: rest } : draft;
  const s = macro.stops[Math.max(0, Math.min(macro.stops.length - 1, stop))];
  return { answers: { ...draft.answers, ...(s.answers ?? {}) }, set: { ...rest, ...(s.set ?? {}) } };
}

export interface MacroKey {
  key: string;
  /** What the draft writes for the key; null: nothing, the base profile's own value applies. */
  value: KeyValue | null;
  /** Typed by hand: not what the slider's stop gives. */
  own: boolean;
  /** The values the slider's stops give this key (the choices of a text key). */
  choices: KeyValue[];
}
/** The keys of a slider as the draft stands: the stop's values, with any typed over them. */
export function keysOf(macro: Macro, draft: ProfileDraft): MacroKey[] {
  const at = stopOf(macro, draft);
  const stop = at === null ? null : macro.stops[at];
  return macroKeys(macro).map((key) => {
    const choices = [...new Set(macro.stops.map((s) => s.keys[key]).filter((v) => v !== undefined))];
    if (key in draft.set) return { key, value: draft.set[key], own: !stop || stop.keys[key] !== draft.set[key], choices };
    return { key, value: macro.through === 'answers' && stop ? stop.keys[key] ?? null : null, own: false, choices };
  });
}
/** The value word of a slider: its stop's, "Custom" when a key was typed over, or that the base profile decides. */
export function wordOf(macro: Macro, draft: ProfileDraft): string {
  if (keysOf(macro, draft).some((k) => k.own)) return 'Custom';
  const at = stopOf(macro, draft);
  return at === null ? 'As the base' : macro.stops[at].word;
}
/** The draft with one reviewed key typed in (null: no longer written). */
export function setKey(draft: ProfileDraft, key: string, value: KeyValue | null): ProfileDraft {
  const rest = Object.fromEntries(Object.entries(draft.set).filter(([k]) => k !== key));
  return { answers: draft.answers, set: value === null ? rest : { ...rest, [key]: value } };
}

/** What the video gets as the draft stands, in words; '' when no stop of the slider says it. */
export function saysOf(macro: Macro, draft: ProfileDraft): string {
  const at = stopOf(macro, draft);
  return at === null || keysOf(macro, draft).some((k) => k.own) ? '' : macro.stops[at].says;
}

/** The keys one answer of the builder gives as it is. */
const FIELDS: Record<string, string> = {
  description: 'description', brand_font_family: 'brand_values.font', audio_track: 'ingest.audio_track',
  caption_style: 'captions.style', caption_highlight: 'captions.highlight',
  camoverlay_style: 'camoverlay.style', camoverlay_corner: 'camoverlay.corner',
  intro: 'render.intro', outro: 'render.outro', render_width: 'render.width', render_height: 'render.height',
};
/** A key to the answer that gives it, where a rule can change that key. */
const ANSWER_OF: Record<string, string> = Object.fromEntries([
  ...Object.entries(FIELDS).filter(([, key]) => key !== 'description').map(([id, key]) => [key, id]), ['render.fps', 'render_fps'], ['brand_values.accent_color', 'accent_colour'],
]);

/** Whether the builder takes the value as that answer; the other corners are a key of their own. */
const takes = (id: string, value: KeyValue): boolean => id !== 'camoverlay_corner' || ['auto', 'left', 'right'].includes(String(value));

/** The draft with values that were written into the saved profile beside it (style notes, a learned correction), so the
 *  sliders show them and saving the profile again keeps them. A value one of the builder's answers gives goes there. */
export function withWritten(draft: ProfileDraft, saved: Record<string, unknown>): ProfileDraft {
  let next: ProfileDraft = { answers: { ...draft.answers }, set: { ...draft.set } };
  for (const [key, value] of Object.entries(saved)) {
    if (typeof value !== 'string' && typeof value !== 'number' && typeof value !== 'boolean') continue;
    const answer = ANSWER_OF[key] && takes(ANSWER_OF[key], value) ? ANSWER_OF[key] : undefined;
    if (answer || (key === 'sound.ambience' && (value === 'auto' || value === 'none'))) {
      next = setKey(next, key, null);
      next.answers[answer ?? 'ambience'] = answer ? value : value === 'auto';
      if (answer === 'render_fps' && !value) delete next.answers.render_fps; // zero follows the source: no answer
    } else next = setKey(next, key, value);
  }
  return next;
}

/** The keys the builder's answers give a value, as the draft answers them. */
function answered(draft: ProfileDraft): Record<string, unknown> {
  const plain: ProfileDraft = { answers: draft.answers, set: {} };
  const out: Record<string, unknown> = {
    'captions.position': ({ top: 0.16, middle: 0.7, bottom: draft.answers.base_profile === 'short-vertical' ? 0.708 : 0.879 } as Record<string, number>)[String(draft.answers.caption_position)],
  };
  for (const [key, id] of Object.entries(ANSWER_OF)) if (draft.answers[id] !== undefined && draft.answers[id] !== null && draft.answers[id] !== '') out[key] = draft.answers[id];
  for (const m of MACROS) {
    const at = m.through === 'answers' ? stopOf(m, plain) : null;
    if (at !== null) Object.assign(out, m.stops[at].keys);
  }
  return out;
}
/** The draft as the saved profile stands now, after its rules were changed beside it: `own` is what its file says,
 *  `all` every value that holds. What was switched off, taken out or undone leaves the draft too. */
export function synced(draft: ProfileDraft, own: Record<string, unknown>, all: Record<string, unknown>): ProfileDraft {
  const given = answered(draft);
  // The server carries other rules over from the file when replacing it.
  const keys = new Set([...Object.keys(ANSWER_OF), ...MACROS.flatMap(macroKeys), ...LOOK_KEYS, ...Object.keys(draft.set)]);
  const more = Object.fromEntries(Object.entries(own).filter(([k, v]) => keys.has(k) && given[k] !== v));
  for (const k of Object.keys(given)) if (!(k in own) && k in all && all[k] !== given[k]) more[k] = all[k];
  return withWritten({ answers: draft.answers, set: {} }, more);
}

/** The keys of the answers `was` gave and `next` no longer does: saving further must not bring them back from the file. */
export const takenBack = (was: ProfileDraft, next: ProfileDraft): string[] => {
  const blank = (v: unknown) => v === undefined || v === null || v === '';
  const gone = (id: string) => !blank(was.answers[id]) && blank(next.answers[id]);
  const keys = Object.entries(ANSWER_OF).filter(([key, id]) => !(key in next.set) && gone(id)).map(([key]) => key);
  // a font file gave its folder, and its name where no family was given
  if (gone('brand_font_file')) keys.push('brand_values.font_dir', ...(blank(next.answers.brand_font_family) ? ['brand_values.font'] : []));
  return [...new Set(keys)];
};

/** How a value stands in a profile file: text in quotes, numbers and true / false bare. */
export const shownValue = (v: KeyValue): string => (typeof v === 'string' ? JSON.stringify(v) : String(v));

/** The keys of a profile text, "section.key" to its value (flat sections only, as the builder writes them). */
export function tomlKeys(toml: string): Record<string, KeyValue> {
  const out: Record<string, KeyValue> = {};
  let section = '';
  for (const raw of toml.split('\n')) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    const head = /^\[([\w.-]+)\]$/.exec(line);
    if (head) { section = head[1]; continue; }
    const m = /^([\w-]+)\s*=\s*(.+)$/.exec(line);
    if (!m) continue;
    const text = m[2];
    let value: KeyValue = text;
    if (text === 'true' || text === 'false') value = text === 'true';
    else if (/^-?\d+(\.\d+)?$/.test(text)) value = Number(text);
    else if (text.startsWith('"')) { try { value = JSON.parse(text) as string; } catch { /* kept as written */ } }
    out[section ? `${section}.${m[1]}` : m[1]] = value;
  }
  return out;
}

/** The name a profile is saved under: lower case, words joined by hyphens (as the builder does it). */
export const profileSlug = (name: string): string => name.trim().toLowerCase().replace(/[-_ ]+/g, '-');

/** Why a name cannot be used, or ''. A built-in profile's name is never written over. */
export function nameProblem(name: string, builtIn: string[]): string {
  const n = name.trim();
  if (!n) return 'Give the profile a name.';
  if (n.length > 80) return 'Use at most 80 characters.';
  if (!/^[A-Za-z0-9][A-Za-z0-9 _-]*$/.test(n)) return 'Use letters, numbers, spaces, underscores and hyphens only.';
  if (builtIn.includes(profileSlug(n))) return 'That is a built-in profile’s name. Choose another.';
  return '';
}

/** True when two drafts would write the same profile. */
export function sameDraft(a: ProfileDraft, b: ProfileDraft): boolean {
  const flat = (d: ProfileDraft) => JSON.stringify([Object.entries(d.answers).sort(([x], [y]) => x.localeCompare(y)), Object.entries(d.set).sort(([x], [y]) => x.localeCompare(y))]);
  return flat(a) === flat(b);
}

/** Copy only keys the builder or the editor can change. Everything else is inherited from the base. */
export function duplicateOf(base: string, label: string, questions: ProfileQuestion[], taken: string[], rows?: ExplainRow[]): ProfileDraft {
  let name = `${label} copy`;
  for (let n = 2; taken.includes(profileSlug(name)); n++) name = `${label} copy ${n}`;
  const answers: Answers = { ...defaultAnswers(questions), name, base_profile: base };
  const set: ProfileDraft['set'] = {};
  if (!rows) return { answers, set };

  const values: Record<string, KeyValue> = {};
  for (const { key, value } of rows) {
    if (typeof value === 'boolean' || typeof value === 'string' || typeof value === 'number') values[key] = value;
  }
  // A blank accent inherits the brand. The builder's yellow would override it.
  answers.accent_colour = values['brand_values.accent_color'] ?? '';
  for (const [id, key] of Object.entries(FIELDS)) if (key in values) { if (takes(id, values[key])) answers[id] = values[key]; else set[key] = values[key]; }
  if (values['render.fps']) answers.render_fps = values['render.fps']; // zero follows the source
  if ('sound.ambience' in values) answers.ambience = values['sound.ambience'] !== 'none';
  const position = values['captions.position'];
  if (position === 0.16 || position === 0.7 || position === 0.879) {
    answers.caption_position = position === 0.16 ? 'top' : position === 0.7 ? 'middle' : 'bottom';
  } else if (typeof position === 'number') set['captions.position'] = position;

  for (const macro of MACROS) {
    if (macro.through === 'set') {
      for (const key of macroKeys(macro)) if (key in values) set[key] = values[key];
    } else if (macro.id === 'pacing') {
      const stop = macro.stops.find((s) => Object.entries(s.keys).every(([key, value]) => values[key] === value));
      if (stop) Object.assign(answers, stop.answers);
      else for (const key of macroKeys(macro)) if (key in values) set[key] = values[key];
    }
  }
  return { answers, set };
}
