// The storyboard in the page: proposal + edits, added up here so that an edit shows at once. The same sum as
// src/rushes/storyboard/edits.py; tests/data/storyboard-edits.json holds the examples both must agree on.
// Nothing here fetches or stores anything.
import { msg } from './locale';
import type { PlacedBlock, TypeBlock, TypeStyle } from './boardType';
import type { Card, Join, PlayBoard, Shot, Source } from './boardPlayer';
import type { Colour } from './livePlan';
import type { NumbersAnswer } from './numbers';
import type { Score } from './scenePlayer';
import { fit, fitOf, heard as named, insertSaid, yearAt, type ClipFit, type InsertFit, type Layout, type Mark, type Run } from './clipTime';
import { undoes, type Change, type Entries, type Operation } from './editLog';
import { pluginNames } from './plugins';
import type { SpeechModel } from './types';

export interface At { file: string; t0: number; t1: number; words?: string[]; end?: string[] }
export interface Seen {
  kind: 'speaker' | 'scene' | 'sound' | 'clip' | 'still' | 'screen' | 'missing';
  file?: string; from?: number; hold?: number; shows?: string; say?: string; why?: string; shot?: number;
  start?: { word: string; t: number };
  /** Whether the speaker stays over it, where somebody or the style decided it. */
  layout?: Layout;
  /** The entry of the style it was chosen by. */
  insert?: string;
  /** Who chose the part of the clip that shows, where an edit laid it there: the words over it, or a person. */
  placed?: 'words' | 'hand';
  more?: Seen[]; otherwise?: Seen; until_then?: Seen; then?: string[];
  /** The picture of the part before goes on here, until the next one comes (src/rushes/storyboard/run_on.py). */
  runs_on?: boolean;
}
export interface BeatCard { kind: 'title-card' | 'end-card' | 'callout'; text: string; sub?: string; t?: number }
export interface Beat {
  id: string; keep: boolean; at: At; rank: number; why: string;
  heard: { text: string; trims: [number, number][] };
  title?: string; seen?: Seen; /** What Rushes proposed, where somebody chose other pictures. */ proposed?: Seen; next?: { join: string; why?: string; hide?: boolean } | null;
  cards?: BeatCard[]; camera?: { kind: string } | null; from?: string; open?: string[];
}
export interface SpeechLanguage {
  requested: string; detected: string; confirmed: string; confidence: number | null; silent?: boolean;
}
export interface LanguageChoice { file: string; code: string }
export interface CaptionFont { key: string; pack: string; lang: string; rtl: boolean }
export interface BoardDoc {
  made?: { [key: string]: unknown; languages?: Record<string, SpeechLanguage>; style?: { 'transcribe.language'?: string } };
  title: string; point: string; seconds: number;
  beats: Beat[]; left_out: Beat[];
  questions: { beat: number; ask: string }[];
  spelling?: { heard: string; write: string }[];
  music?: { mood?: string; where?: string; track?: string } | null;
  problems: string[];
  /** What the video promises (#849): other titles and a picture for the thumbnail, when the engine proposes them. */
  alternative_titles?: string[];
  thumbnail?: { file: string; time: number; idea: string } | null;
  /** What Rushes changed because no step could make it: `id` is the part, empty for the whole video. */
  adapted?: { id: string; what: string }[];
}
export type NoEdge = 'runs_on' | 'unfinished' | 'source_ends';
export interface Said { words: [string, number, number][]; before: number | null; after: number | null; /** Word edges without a clean start or end, and why. */ no_start?: [number, NoEdge][]; no_end?: [number, NoEdge][]; /** Its words set as large type, where the profile does that. */ type?: TypeBlock[]; /** The times that are named. */ times?: Mark[] }
export type Words = Record<string, Said>;
export interface FileInfo { key: string; colour?: Colour; kind: string; duration: number; width?: number | null; height?: number | null; fps?: number | null; source_fps?: number; voice: boolean; light: boolean[]; run?: Run; found?: boolean; source?: PictureSource }
/** Whose a found picture is, and its terms. */
export interface PictureSource { maker: string; terms: string; url: string; page: string; credit: boolean }
export interface Making {
  state: 'running' | 'done' | 'failed' | 'stopped';
  step: 'speech-model' | 'files' | 'reading' | 'sketch-pictures' | 'read' | 'sketch' | 'story' | 'done';
  started: number;
  files: { name: string; kind: string; duration: number; words: number | null; pictures: boolean }[];
  improved: number; problems: string[]; error: string;
  /** What it waits for before it can begin, and how far that is; `needs`: what it ended without. */
  waits?: SpeechModel; needs?: 'speech-model' | '';
}
export interface PluginOffer {
  id: string; name: string; description?: string; reason: string; alternative: string;
  ready: boolean; installable: boolean; download_bytes: number; accepted?: boolean;
  version: string; files_sha256: string; template: string; template_sha256: string;
  params: { title?: string; order?: string; spacing?: number }; duration: number; computer: 'local'; references: string[];
  licence: string;
}
export interface PluginChoice {
  id: string; decision: 'use' | 'scene' | 'video' | 'always'; fallback: 'recording' | 'stop';
  offer_sha256?: string;
}
export interface PluginResult {
  suggested: string; used: string; why: string; reason: string; licence?: string; version?: string;
  part?: number; title?: string; comparison?: 'Visible' | 'Recording' | 'Different' | 'Could not tell'; similarity?: number | null;
}
export const pluginName = (id: string) => pluginNames.get(id) ?? id;
export interface BoardAnswer {
  /** The style chooses one language for all recordings. */
  language_fixed?: boolean;
  caption_fonts?: Record<string, CaptionFont>;
  plugins?: Record<string, PluginOffer>;
  plugin_owner?: boolean;
  plugin_taste?: { allow: string[] };
  plugin_results?: Record<string, PluginResult>;
  /** The shape the video gets, where it is not simply that of its recording. */
  frame?: { width: number; height: number };
  /** `none`: what the person said the video should be; later it is in the log. */
  brief?: string;
  /** `none`: how many recordings the project has. */
  recordings?: number;
  /** problem: why a storyboard that is there cannot be shown (`none`). */
  state: 'none' | 'ready'; problem?: string; stamp: string; making: Making | null;
  rev: string; newest: string; board: BoardDoc; words: Words; captions: Record<string, [number, number, string, number[]?][]>;
  /** The drawn scenes, each `at` seconds into its first part (src/rushes/storyboard/drawn.py); `film`: the same scene
   * with made pictures, once it is painted. */
  scenes?: { part: string; at: number; dur: number; score: Score; film?: { key: string; at: number; dur: number } }[];
  /** The tables of the project, and per part the picture of numbers it shows (src/rushes/storyboard/numbers.py). */
  numbers?: NumbersAnswer;
  files: Record<string, FileInfo>; log: { start: Entries; operations: Operation[] };
  approval?: Approval;
  strategy?: Strategy;
  /** Every file that can be laid over a part, and the pictures to take or to leave (src/rushes/storyboard/offers.py). */
  pictures?: PictureFile[]; offers?: Offer[]; pages?: PagesAnswer;
  /** The speaker can stay over a clip in this video. */
  speaker?: boolean;
  /** How the large words look; absent: the profile has none. `making`: their places are being worked out. */
  type?: TypeStyle;
}
/** Web pages (src/rushes/pages.py): where one could be shown, whether an address can be opened here, and those that show. */
export interface PageOffer { id: string; address: string; name: string; part: string; word: string; t: number; why: string; heard: boolean; seconds: number }
export interface PageLine { text: string; box: number[]; area: number[] }
export interface WebPage {
  /** `sent`: what the page sent; the same page opened again may have other lines. */
  id: string; sent?: string; kind: 'page' | 'screenshot'; address: string; title: string; day: string; look: 'dark' | 'light';
  width: number; height: number; lines: PageLine[]; notices: number; missing: number;
  /** A cookie notice may still be in the picture; the page went on below what is kept; what became of an address that was refused. */
  notice_left?: boolean; cut_off?: boolean; note?: string;
  /** The largest part of the video's shape, how close one can go, and the part that is shown at first. */
  frame: [number, number]; zoom: number; area: number[];
  /** The video, in pixels. */
  size: [number, number];
}
export interface PageShot { file: string; address: string; title: string; day: string; look: 'dark' | 'light'; kind: 'page' | 'screenshot'; from: { id: string; area: number[]; line: number | null; sent?: string }; sharp: boolean }
export interface PagesAnswer { offers: PageOffer[]; can: { ok: boolean; why: string; fix: string }; shots: Record<string, PageShot> }
export interface PictureFile { file: string; kind: 'clip' | 'still'; seconds: number; of: string; /** What decides which part of it shows. */ fit?: ClipFit; /** The same for each insert of the style, where several show this file. */ fits?: InsertFit[]; /** Its picture was looked at for years. */ looked?: boolean }
export interface Offer {
  id: string; of: 'style' | 'folder'; file: string; kind: 'clip' | 'still';
  /** null: a new file that has no place yet; it is shown on the part the person chooses. */
  part: string | null; word: string; from: number; hold: number;
  /** How long it can be seen there, and which picture it takes the place of. */
  seconds: number; instead: string;
  /** What taking it changes; empty: there is no time to show it, or no place yet. */
  set: Change[];
}
/** What is decided before the parts (src/rushes/storyboard/strategy.py): the page shows it and sends an option's `set`. */
export interface Strategy {
  decisions: Decision[];
  /** Per level, the open decisions to ask about, in order. */
  ask: Record<'hands-off' | 'guided' | 'hands-on', string[]>;
  /** "Decide the rest for me". */
  rest: Change[];
  /** A new purpose is worth making the storyboard again for. */
  again: boolean;
  /** Changes made before that do not fit the storyboard shown now. */
  unfit: string[];
  /** The same answer for the third time: ask once whether it goes into the profile (`own`), or a new one called `name`. */
  offer?: { what: string; times: number; keys: string[]; own: boolean; name: string } | null;
}
export interface Decision {
  id: string; about: string; ask: string; depends: string; free: 'brief' | 'title' | 'note'; unknown: boolean;
  state: 'open' | 'decided' | 'handed' | 'known'; by: 'person' | 'agent' | 'rushes'; chosen: string; why: string;
  options: Option[]; brief: string;
  /** The changes that take back the answer it has; `handed`: those of "You decide". */
  clear: Change[]; handed: Change[]; op: string | null;
}
export interface Option {
  id: string; label: string; short: string; why: string; say: string; recommended: boolean; now: boolean; set: Change[];
  touches: { id: string; title: string }[]; seconds: number;
  /** Changes made by hand that stay instead, and parts changed by hand that go. */
  keeps: string[]; loses: string[];
  show: { part: string } | null;
  /** The start of the video with this music: 'none', a mood, or 'profile' for what the profile plays. */
  hear?: Heard | null;
}
export interface Heard { music: string; level: number }
/** The music somebody decided on, to hear in the storyboard; null: nobody has, and the storyboard plays none. */
export function heard(entries: Entries): Heard | null {
  const own = entries.sound as { music?: string; place?: 'up' | 'down' } | undefined;
  if (own?.music) return { music: own.music, level: 1 };
  return own?.place === 'up' ? { music: 'profile', level: 0.5 } : null;
}
/** Pictures of the style that the approved storyboard leaves out (qa.json `info.storyboard_left_out`). */
export interface LeftOut { file: string; part: number | null; title: string; word: string }
/** What the person approved, against what the page shows. */
export interface Approval {
  state: 'none' | 'approved' | 'changed';
  /** The version of what is shown: approving sends it back, so nothing unseen is ever approved. */
  seen: string; at: string | null; by: 'person' | 'agent' | 'profile' | null;
  changes: { id: string; n: number; title: string; what: 'changed' | 'added' | 'removed' | 'unsupported' | 'item'; why?: string }[];
  /** What no step can make (the changes with what = item), as one question. Approving again is the yes. */
  question?: string;
}
/** The finished video against the approved storyboard (qa.json `info.storyboard_match`). */
export interface StoryboardMatch {
  plugins?: PluginResult[];
  parts: number; as_approved: number; faults: number;
  differences: { part: number | null; id: string; title: string; what: string; state: 'adjusted' | 'fault'; why: string }[];
  /** Parts the finished video does not show clearly enough to tell. Never a reason to stop. */
  unsure?: { part: number; id: string; title: string; what: string; why: string }[];
  /** What was compared, and whether in the finished video itself or only in the plan of the edit. */
  how?: { what: string; how: string; seen: boolean }[];
}
export function matchLine(m: StoryboardMatch): string {
  if (m.faults) return `${m.faults} ${m.faults === 1 ? 'check' : 'checks'} failed${m.as_approved < m.parts ? ` · ${m.as_approved} of ${m.parts} parts as approved` : ''}`;
  if (m.as_approved === m.parts) return m.parts === 1 ? 'The part is as you approved it' : `All ${m.parts} parts as approved`;
  return `${m.as_approved} of ${m.parts} parts as approved`;
}
/** A reason as a sentence, with one full stop. */
export const sentence = (why: string) => `${why.charAt(0).toUpperCase()}${why.slice(1).replace(/[.\s]+$/, '')}.`;
/** The changes since the approval, in a few words. */
export function changedParts(rows: Approval['changes'], most = 3): string {
  const said = { changed: '', added: ' (new)', removed: ' (removed)', unsupported: '', item: '' };
  const names = rows.map((r) => (r.id ? `${r.title ? `“${r.title}”` : `part ${r.n}`}${said[r.what]}` : r.title));
  const head = names.slice(0, most), more = names.length - head.length;
  if (more > 0) return `${head.join(', ')} and ${more} more`;
  return head.length > 1 ? `${head.slice(0, -1).join(', ')} and ${head.at(-1)}` : (head[0] ?? '');
}

/** Why the approval waits, in one or two sentences, and what the button says. */
export function whyAgain({ changes, question = '' }: Pick<Approval, 'changes' | 'question'>): string {
  const rows = changes.filter((r) => r.what !== 'item');
  if (question) return [rows.length ? whyAgain({ changes: rows }) : '', question].filter(Boolean).join(' ');
  const odd = rows.filter((r) => r.what === 'unsupported'), changed = rows.filter((r) => r.what !== 'unsupported');
  const first = odd[0];
  if (!first) return `Changed since you approved it: ${changedParts(changed)}. Only what depends on that is made again.`;
  const more = odd.length > 1 ? ` ${odd.length - 1} more ${odd.length > 2 ? 'parts have' : 'part has'} the same problem.` : '';
  const also = changed.length ? ` Also changed: ${changedParts(changed)}.` : ' Change it, or approve it as it is.';
  return `Part ${first.n}${first.title ? ` (“${first.title}”)` : ''} does not fit the recording: ${first.why}.${more}${also}`;
}
export function approveLabel({ state, changes }: Approval): string {
  const items = changes.filter((r) => r.what === 'item').length;
  if (items && items === changes.length) return items === 1 ? 'Continue without it' : 'Continue without them';
  return state === 'changed' ? 'Approve and build again' : 'Approve and build';
}

export const LEAD_S = 0.08;
export const TAIL_S = 0.18;
export const PART_MIN_S = 0.5;
const SPAN_MIN_S = 0.04;
const EPS = 1e-3;
export const TITLE_MOST = 120;
/** How far one step shortens a part nobody speaks in. */
export const STEP_S = 0.5;

export interface Part {
  id: string; keep: boolean; t0: number; t1: number; spans: [number, number][]; s: number; rank: number;
  moved: boolean; cut: boolean;
  /** Where it starts in the video; for a part that is out: where it would. */
  from: number;
  /** Its number in the video; null while it is out. */
  n: number | null;
  join?: string;
  /** Only when somebody decided it: the camera of the proposal holds otherwise. */
  camera?: 'push-in' | 'still';
  /** Its last picture goes on in the next part, for so many seconds (`_runs_on` in edits.py). */
  on?: number;
}
/** The video has no clean start or end by the rule of the final check; `near`: the nearest line that has one. */
export interface EdgeNote { side: 'start' | 'end'; id: string; why: NoEdge; near: { id: string; t: number } | null }
export interface Resolved { title: string; seconds: number; parts: Part[]; lost: string[]; edges?: EdgeNote[] }

const r3 = (x: number) => Math.floor(x * 1000 + 0.5) / 1000;
type Row = Record<string, unknown>;
const of = <T>(entries: Entries, key: string, field: string, otherwise: T): T => {
  const row = entries[key] as Row | undefined;
  return row && field in row ? (row[field] as T) : otherwise;
};
export const beatsOf = (doc: BoardDoc): Beat[] => [...doc.beats, ...doc.left_out];

/** The parts in playing order, removed ones among them where they would play. */
export function resolve(doc: BoardDoc, words: Words, entries: Entries): Resolved {
  const parts: Part[] = beatsOf(doc).map((b) => {
    let t0 = of(entries, `beats/${b.id}/start`, 't0', b.at.t0);
    let t1 = of(entries, `beats/${b.id}/end`, 't1', b.at.t1);
    t0 = Math.max(b.at.t0, Math.min(t0, b.at.t1));
    t1 = Math.min(b.at.t1, Math.max(t1, b.at.t0));
    if (t1 - t0 < PART_MIN_S) [t0, t1] = [b.at.t0, b.at.t1];
    const spans = spansOf(words[b.id], t0, t1, b.heard.trims);
    return {
      id: b.id, keep: of(entries, `beats/${b.id}/keep`, 'keep', b.keep), t0: r3(t0), t1: r3(t1), spans,
      s: r3(spans.reduce((sum, [a, c]) => sum + (c - a), 0)), rank: of(entries, `order/${b.id}`, 'rank', b.rank),
      moved: Object.hasOwn(entries, `order/${b.id}`), cut: Math.abs(t0 - b.at.t0) > EPS || Math.abs(t1 - b.at.t1) > EPS,
      from: 0, n: null, ...((entries[`beats/${b.id}/camera`] || {}) as Pick<Part, 'camera'>),
    };
  });
  parts.sort((a, b) => a.rank - b.rank || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const follows = new Map(doc.beats.map((b, i) => [b.id, doc.beats[i + 1]?.id]));
  const joins = new Map(doc.beats.map((b) => [b.id, b.next?.join ?? 'cut']));
  const kept = parts.filter((p) => p.keep);
  let clock = 0;
  let n = 0;
  for (const p of parts) {
    p.from = r3(clock);
    if (!p.keep) continue;
    p.n = ++n;
    clock += p.s;
  }
  kept.forEach((p, i) => {
    const next = kept[i + 1];
    const join = joins.get(p.id) ?? 'cut';
    p.join = !next ? 'end' : join === 'end' || (join === 'none' && follows.get(p.id) !== next.id) ? 'cut' : join;
  });
  runsOn(doc, kept);
  const known = new Set(parts.map((p) => p.id));
  const lost = Object.keys(entries).filter((k) => /^(beats|order)\//.test(k) && !k.endsWith('/fit') && !known.has(k.split('/')[1])).sort();
  const edges = edgeNotes(doc, words, kept);
  return { title: (entries.title as string | undefined) ?? doc.title, seconds: r3(clock), parts, lost, ...(edges.length && { edges }) };
}

/** How long the last picture of a part goes on in the next one, over every part it fills; the same as `_runs_on` in edits.py. */
function runsOn(doc: BoardDoc, kept: Part[]): void {
  if (!doc.beats.some((b) => b.seen?.runs_on)) return;
  const pics = new Map(beatsOf(doc).map((b) => [b.id, picturesOf(b)]));
  const at = (p: Part, s: Seen) => (s.start ? inPart(p, s.start.t) : 0);
  for (let i = kept.length - 2; i >= 0; i--) {
    const a = kept[i], b = kept[i + 1], last = pics.get(a.id)!.at(-1), then = pics.get(b.id)!, [first] = then;
    if (!last || !first?.runs_on || first.start || first.file !== last.file || at(a, last) + (last.hold || a.s) < a.s - 0.05) continue;
    const on = Math.min(b.s, first.hold || b.s, ...then.slice(1, 2).map((s) => at(b, s)));
    a.on = r3(on + (then.length === 1 && on >= b.s - 0.05 ? b.on ?? 0 : 0));
  }
}

/** The pictures over a part, as they come one after the other. */
function picturesOf(b: Beat): Seen[] {
  const s = b.seen;
  // a part of a recording nobody speaks in shows that recording itself: nothing lies over it
  if (!s || !['clip', 'still', 'screen'].includes(s.kind) || (s.file === b.at.file && !s.otherwise && !s.more)) return [];
  return [s, ...(s.more ?? [])];
}

const SAME_EDGE_S = 0.02;
const NEAR_WORDS = 6;
const SENTENCE = /[.?!…]["')\]]*$/;
const whyNot = (said: Said | undefined, side: 'start' | 'end', t: number): NoEdge | null =>
  said?.[`no_${side}`]?.find(([x]) => Math.abs(x - t) < SAME_EDGE_S)?.[1] ?? null;

function edgeNotes(doc: BoardDoc, words: Words, kept: Part[]): EdgeNote[] {
  const beats = beatsOf(doc);
  const out: EdgeNote[] = [];
  for (const side of kept.length ? (['start', 'end'] as const) : []) {
    const start = side === 'start';
    const field = start ? 't0' : 't1';
    const p = start ? kept[0] : kept[kept.length - 1];
    const own = beats.find((b) => b.id === p.id)!;
    const said = words[p.id];
    const why = whyNot(said, side, p[field]);
    if (!why) continue;
    const inside = (said?.words ?? []).filter(([, a, c]) => !takenOut(a, c, own.heard.trims));
    let spots = inside
      .filter(([w, a, c], i) => (start ? i === 0 || SENTENCE.test(inside[i - 1][0]) : SENTENCE.test(w))
        && (start ? p.t1 - a : c - p.t0) >= PART_MIN_S && !whyNot(said, side, start ? a : c))
      .map(([, a, c]) => ({ id: p.id, t: start ? a : c }));
    if (!spots.length) {
      spots = beats
        .filter((b) => b.id !== p.id && b.at.file === own.at.file && words[b.id]?.words.length && !whyNot(words[b.id], side, b.at[field]))
        .map((b) => ({ id: b.id, t: b.at[field] }));
    }
    const near = spots.reduce<{ id: string; t: number } | null>((best, s) => (best && Math.abs(best.t - p[field]) <= Math.abs(s.t - p[field]) ? best : s), null);
    out.push({ side, id: p.id, why, near });
  }
  return out;
}

const STUMBLE_AIR_S = 0.15 / 2 + 0.005;
/** Whether a word goes with one of a part's cuts (`taken_out` in edits.py). */
const takenOut = (t0: number, t1: number, trims: [number, number][]) =>
  trims.some(([a, b]) => (a <= (t0 + t1) / 2 && (t0 + t1) / 2 <= b) || (a - STUMBLE_AIR_S <= t0 && t1 <= b + STUMBLE_AIR_S));

/** A note about the start or the end, in words; the same as `edge_text` in edits.py. */
export function edgeText(note: EdgeNote, words: Words): string {
  const start = note.side === 'start';
  const said = start ? 'The video cannot start here: there is no pause before the first word.'
    : note.why === 'source_ends' ? 'The end may sound cut off: the recording stops right after the last word.'
    : note.why === 'unfinished' ? 'The end will sound cut off: the sentence is not finished.'
    : 'The end will sound cut off: there is no pause after the last word.';
  const { near } = note;
  if (!near) return said;
  return `${said} The nearest line ${start ? 'that can' : 'with a clean end'}: “${nearestLine(near, words, start)}”`;
}

export function nearestLine(near: NonNullable<EdgeNote['near']>, words: Words, start = true): string {
  let line = words[near.id].words.filter(([, a, c]) => (start ? a >= near.t - EPS : c <= near.t + EPS)).map(([w]) => w);
  if (line.length > NEAR_WORDS) line = start ? [...line.slice(0, NEAR_WORDS), '…'] : ['…', ...line.slice(-NEAR_WORDS)];
  return line.join(' ');
}

function spansOf(said: Said | undefined, t0: number, t1: number, trims: [number, number][]): [number, number][] {
  let a = t0;
  let b = t1;
  if (said?.words.length) {
    const ends = said.words.filter((w) => w[2] <= t0 + EPS).map((w) => w[2]);
    const starts = said.words.filter((w) => w[1] >= t1 - EPS).map((w) => w[1]);
    const before = ends.length ? Math.max(...ends) : said.before;
    const after = starts.length ? Math.min(...starts) : said.after;
    a -= before === null ? LEAD_S : Math.min(LEAD_S, Math.max(0, (t0 - before) / 2));
    b += after === null ? TAIL_S : Math.min(TAIL_S, Math.max(0, (after - t1) / 2));
  }
  const out: [number, number][] = [];
  let at = Math.max(0, a);
  for (const [x, y] of trims) {
    if (y <= at || x >= b) continue;
    if (x - at >= SPAN_MIN_S) out.push([r3(at), r3(x)]);
    at = y;
  }
  if (b - at >= SPAN_MIN_S) out.push([r3(at), r3(b)]);
  return out;
}

/** Where a time of the recording plays, in seconds from the start of the part. */
export function inPart(p: Part, t: number): number {
  let s = 0;
  for (const [a, b] of p.spans) {
    if (t < a) return s;
    if (t <= b) return s + t - a;
    s += b - a;
  }
  return s;
}

// ---- shortening ----

/** The places a part can start or end at: word edges, or every half second where nobody speaks. */
export function edges(b: Beat, said: Said | undefined): { starts: number[]; ends: number[] } {
  const { t0, t1 } = b.at;
  const words = (said?.words ?? []).filter(([, x, y]) => !b.heard.trims.some(([a, c]) => (x + y) / 2 >= a && (x + y) / 2 <= c));
  if (words.length) {
    return {
      starts: [t0, ...words.slice(1).map((w) => w[1])].filter((t, i, all) => !i || t > all[i - 1]),
      ends: [...words.slice(0, -1).map((w) => w[2]), t1].filter((t, i, all) => !i || t > all[i - 1]),
    };
  }
  const steps: number[] = [];
  for (let t = t0; t < t1 - EPS; t += STEP_S) steps.push(r3(t));
  return { starts: steps, ends: [...steps.slice(1), t1] };
}

/** The next start or end `by` steps away that leaves a part worth playing; null when there is none. */
export function step(b: Beat, said: Said | undefined, p: { t0: number; t1: number }, side: 'start' | 'end', by: number): number | null {
  const { starts, ends } = edges(b, said);
  const list = side === 'start' ? starts : ends;
  const now = side === 'start' ? p.t0 : p.t1;
  const i = list.reduce((best, t, k) => (Math.abs(t - now) < Math.abs(list[best] - now) ? k : best), 0) + by;
  if (i < 0 || i >= list.length) return null;
  const s = side === 'start' ? p.t1 - list[i] : list[i] - p.t0;
  return s < PART_MIN_S ? null : list[i];
}

/** The allowed edge nearest to `t`. */
export function snap(b: Beat, said: Said | undefined, p: { t0: number; t1: number }, side: 'start' | 'end', t: number): number {
  const { starts, ends } = edges(b, said);
  const fits = side === 'start' ? starts.filter((x) => p.t1 - x >= PART_MIN_S) : ends.filter((x) => x - p.t0 >= PART_MIN_S);
  return fits.reduce((best, x) => (Math.abs(x - t) < Math.abs(best - t) ? x : best), side === 'start' ? p.t0 : p.t1);
}

/** The ranks that put a part at place `to` (from 0) of the parts that play; usually one, all of them when two are equal. */
export function place(parts: Part[], id: string, to: number): Record<string, number> {
  const rest = parts.filter((p) => p.keep && p.id !== id);
  const a = rest[to - 1]?.rank;
  const b = rest[to]?.rank;
  if (a === undefined) return { [id]: (b ?? 0) - 1 };
  if (b === undefined) return { [id]: a + 1 };
  const mid = (a + b) / 2;
  if (mid > a && mid < b) return { [id]: mid };
  const row = [...rest.slice(0, to), parts.find((p) => p.id === id)!, ...rest.slice(to)];
  return Object.fromEntries(row.map((p, i) => [p.id, i + 1]));
}

// ---- words ----

/** At most `most` characters of a text, as the server counts them: an emoji stays whole or goes. */
export const upTo = (text: string, most: number): string => (text.length > most ? [...text].slice(0, most).join('') : text);
const clip = (text: string, most: number) => (text.length <= most ? text : `${upTo(text, most).replace(/\s+\S*$/, '')}…`);
export const clock = (t: number) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`;
export const seconds = (s: number) => `${s < 10 ? s.toFixed(1) : Math.round(s)} s`;

/** What a part is called: its title, else how it begins, else where it comes from. */
export function nameOf(b: Beat): string {
  return b.title || (b.heard.text ? clip(b.heard.text, 34) : `${fileName(b.at.file)} at ${clock(b.at.t0)}`);
}

/** Rules keep usable speech in recording order. Describe the proposal's actual boundaries and cuts, including on
 * saved boards with no written reason. The explanation belongs to the proposal, even after a part moves. */
export function whyOf(doc: BoardDoc, b: Beat, part: Part): string {
  if (b.keep !== part.keep) return part.keep ? msg('board.back') : msg('board.removed');
  const why = b.why?.trim();
  if (why) return why[0].toUpperCase() + why.slice(1) + (SENTENCE.test(why) ? '' : '.');
  if (!part.keep) return msg('board.leftOut');
  const { text, trims } = b.heard;
  if (!text) {
    const length = seconds(b.at.t1 - b.at.t0);
    if ((b.proposed ?? b.seen)?.kind === 'still') return msg('board.still', { length });
    return msg('board.shot', { length });
  }
  const i = doc.beats.findIndex((beat) => beat.id === b.id);
  const next = doc.beats[i + 1];
  const end = clip(text.split(/\s+/).slice(-3).join(' ').replace(/[.,;:?!…]+$/, ''), 36);
  if (trims.length) {
    const skipped = trims.reduce((s, [a, z]) => s + z - a, 0);
    return msg('board.skip', { duration: seconds(skipped) });
  }
  if (b.next?.hide && next?.at.file === b.at.file && next.at.t0 > b.at.t1) {
    return msg('board.gap', { end, duration: seconds(next.at.t0 - b.at.t1) });
  }
  if (i === 0 && text.endsWith('?')) return msg('board.question', { end });
  if (SENTENCE.test(text)) {
    if (b.next?.join === 'end') return msg('board.finish', { end });
    return msg('board.split', { end });
  }
  if (b.next?.join === 'none' || b.next?.why === 'the voice runs on') {
    if (/[,;:—–]["')\]]*$/.test(b.at.end?.at(-1) ?? '')) return msg('board.clause', { end });
    if (next?.heard.text) {
      const start = clip(next.heard.text.split(/\s+/).slice(0, 3).join(' '), 36);
      return msg('board.short', { start });
    }
  }
  if (b.next?.why === 'another view') return msg('board.view', { end });
  return msg('board.order', { time: clock(b.at.t0), end });
}
/** A file the way a person would say it: "low-water_02.mp4" is "low water 02". */
export const fileName = (file: string) => file.replace(/\.[^.]+$/, '').replace(/[-_]+/g, ' ');
const lower = (text: string) => (/^[A-Z][a-z]/.test(text) || /^A /.test(text) ? text[0].toLowerCase() + text.slice(1) : text);

function view(s: Seen): string {
  const shows = s.shows?.replace(/\.$/, '');
  if (s.kind === 'speaker') return 'The speaker, on camera';
  if (s.kind === 'scene') return shows && shows !== 'The picture has not been checked' ? shows : msg('board.original');
  if (s.kind === 'sound') return 'No picture: this is a sound recording';
  if (s.kind === 'missing') return s.say?.replace(/\.$/, '') ?? 'A shot that is not filmed yet';
  return (shows ?? `Your clip “${fileName(s.file ?? '')}”`) + (s.runs_on ? ' runs on' : '');
}
/** What is seen, line by line. `missing`: the first line is a shot nobody has yet. `title`: the board's title, which the
 *  title card says. */
export function seenLines(b: Beat): { missing: boolean; lines: string[] } {
  const s = b.seen;
  if (!s) return { missing: false, lines: [b.heard.text ? 'The recording itself' : `Your clip “${fileName(b.at.file)}”`] };
  const lines = [view(s)];
  if (s.kind === 'missing') {
    lines[0] = lines[0][0].toUpperCase() + lines[0].slice(1);
    if (s.until_then) lines.push(`Until you have it: ${lower(view(s.until_then))}`);
  } else if (s.start) lines[0] += `, from the word “${s.start.word}” on`;
  for (const m of s.more ?? []) lines.push(`Then ${lower(view(m))}${m.start ? `, from “${m.start.word}” on` : ''}`);
  for (const t of s.then ?? []) lines.push(`Then the camera turns: ${lower(t)}`);
  for (const c of b.cards ?? []) lines.push(`Text on screen: “${c.text}”`);
  return { missing: s.kind === 'missing', lines };
}

/** The sources of the pictures a part shows, each once. */
export function sourcesOf(b: Beat, files: Record<string, FileInfo>): PictureSource[] {
  const s = b.seen;
  const names = s ? [s, ...(s.more ?? []), ...(s.until_then ? [s.until_then] : [])].map((v) => v.file) : [];
  return [...new Set(names)].flatMap((n) => (n && files[n]?.source ? [files[n].source!] : []));
}

export interface Token { text: string; t0: number; t1: number; out: boolean }
/** The words of a part, those cut away marked. */
export function tokens(doc: BoardDoc, b: Beat, said: Said | undefined, p: Part): Token[] {
  const spelling = new Map((doc.spelling ?? []).filter((s) => !/\s/.test(s.heard)).map((s) => [s.heard.toLowerCase(), s.write]));
  return (said?.words ?? [])
    .filter(([, x, y]) => !b.heard.trims.some(([a, c]) => (x + y) / 2 >= a && (x + y) / 2 <= c))
    .map(([w, x, y]) => {
      const [, word, tail] = /^(.*?)([.,!?;:]*)$/.exec(w)!;
      return { text: (spelling.get(word.toLowerCase()) ?? word) + tail, t0: x, t1: y, out: (x + y) / 2 < p.t0 || (x + y) / 2 > p.t1 };
    });
}

/** What the video promises: the title and, only when the engine proposed them, other titles and a thumbnail picture. */
export function promiseOf(doc: BoardDoc, title: string): { titles: string[]; thumbnail: { file: string; time: number; idea: string } | null } {
  const others = (doc.alternative_titles ?? []).slice(0, 2);
  // a title that was replaced can be taken back from here as well
  return { titles: [doc.title, ...others].filter((t) => t && t !== title && (others.length > 0 || t !== doc.title)), thumbnail: doc.thumbnail ?? null };
}

// ---- playing ----

export interface Media { filter?(key: string): string; light(key: string, piece: number): string; voice(key: string): string; still(key: string, at: number): string; music?(mood: string): string; font?(pair: string, level: 'small' | 'big'): string; captionFont?(key: string): string }
const MUSIC_GAIN = 0.5; // a first impression of the music, not the mix: that is made by the full edit
const JOINS: Record<string, Join> = {
  dissolve: { style: 'dissolve', s: 0.4 }, dip: { style: 'dip', s: 0.6 }, whip: { style: 'whip', s: 0.3 },
  zoom: { style: 'zoom', s: 0.4 }, slide: { style: 'slide', s: 0.4 },
};

export interface Shown { seen: Seen; at: number; end: number }
const FLASH_S = 1;
/** The part of the file that plays after filling a short gap, as in storyboard/run_on.py. */
function clipWindow<T extends number | null>(start: T | ((shown: number) => T), hold: number, gap: number, length: number) {
  const shown = Math.min(length, hold + (gap > 0 && gap < FLASH_S - 1e-6 ? gap : 0));
  const first = typeof start === 'function' ? start(shown) : start;
  return { first, end: Math.min(length, (first ?? 0) + shown) };
}
function requested(b: Beat, p: Part): Shown[] {
  const all = picturesOf(b).map((x) => ({ seen: x, at: x.start ? inPart(p, x.start.t) : 0 }));
  return all.map(({ seen, at }, i) => ({ seen, at, end: Math.min(p.s, at + (seen.hold ?? p.s), all[i + 1]?.at ?? Infinity) }));
}
const shownOver = (b: Beat, p: Part): Shown[] => requested(b, p).filter((x) => x.end - x.at > 0.2);
/** Every picture of the part, including one with no time to show. */
export function laidOver(b: Beat, p: Part, files: PictureFile[] = []): Shown[] {
  const rows = requested(b, p);
  closeGaps(rows, (file) => files.find((f) => f.file === file)?.seconds);
  return rows;
}

// ---- the pictures of a part ----

const PICTURE_MIN_S = 0.5;
/** The storyboard with the pictures of the edits, so that a change shows before the server answers (`pictured` in edits.py). */
export function pictured(doc: BoardDoc, entries: Entries): BoardDoc {
  const title = entries.title as string | undefined;
  const part = (b: Beat): Beat => {
    if (title && b.cards) b = { ...b, cards: b.cards.map(c => (c.kind === 'title-card' ? { ...c, text: title } : c)) };
    const seen = (entries[`beats/${b.id}/seen`] as { seen?: Seen | { kind: 'filmed' } } | undefined)?.seen;
    const { proposed, ...rest } = b, first = 'proposed' in b ? proposed : b.seen;
    if (!seen) return 'proposed' in b ? { ...rest, seen: first } : b;
    const own = first?.otherwise ?? first?.until_then ?? first ?? { kind: 'scene' as const, shows: 'The picture has not been checked' };
    return { ...b, seen: seen.kind === 'filmed' ? own : { ...seen, otherwise: own }, proposed: first };
  };
  return { ...doc, beats: doc.beats.map(part), left_out: doc.left_out.map(part) };
}
/** Without the title card where a plugin draws the title: as in approve.py, either decision replaces it. */
export function drawnTitle(doc: BoardDoc, entries: Entries): BoardDoc {
  const part = (b: Beat): Beat => ((entries[`beats/${b.id}/plugin`] as PluginChoice | undefined)?.id === 'graphics/cinetic' && b.cards ? { ...b, cards: b.cards.filter(c => c.kind !== 'title-card') } : b);
  return { ...doc, beats: doc.beats.map(part), left_out: doc.left_out.map(part) };
}
/** The offers nobody has answered yet: one that was taken or left goes at once, before the server has made its list again. */
export function openOffers(offers: Offer[], entries: Entries): Offer[] {
  const set = (c: Change) => 'to' in c && JSON.stringify(entries[c.entry]) === JSON.stringify(c.to);
  return offers.filter((o) => !Object.hasOwn(entries, `offers/${o.id}`) && !(o.set.length && o.set.every(set)));
}
/** A picture as an edit holds it. */
function bare({ kind, file, from, hold, start, shows, why, layout, insert, placed, runs_on }: Seen): Seen {
  return { kind, file, from: from ?? 0, hold: hold ?? 6, ...(start && { start }), ...(shows && { shows }), ...(why && { why }), ...(layout && { layout }), ...(insert && { insert }), ...(placed && { placed }), ...(runs_on && { runs_on }) };
}
/** The entry that lays these pictures over a part, in the order they start. */
export function lay(id: string, rows: Seen[]): Record<string, unknown> {
  const [first, ...more] = rows.map(bare).sort((a, b) => (a.start?.t ?? -1) - (b.start?.t ?? -1));
  return { [`beats/${id}/seen`]: { seen: first ? { ...first, ...(more.length && { more }) } : { kind: 'filmed' } } };
}
const secondsOf = (files: PictureFile[], s: Seen) => (s.kind === 'still' ? Infinity : (files.find((f) => f.file === s.file)?.seconds || Infinity) - (s.from ?? 0));
const put = (all: Shown[], i: number, to: Seen): Seen[] => all.map((x, k) => (k === i ? to : x.seen));

/** The pictures with one of them started a word earlier or later; null when there is no such word. */
export function startPicture(b: Beat, p: Part, said: Said | undefined, i: number, by: -1 | 1): Seen[] | null {
  const all = laidOver(b, p), one = all[i], words = edges(b, said).starts.filter((t) => t >= p.t0 - EPS && t < p.t1 - EPS);
  if (!one || !words.length) return null;
  const now = one.seen.start?.t ?? p.t0;
  const k = words.reduce((best, t, n) => (Math.abs(t - now) < Math.abs(words[best] - now) ? n : best), 0) + by;
  const t = words[k];
  if (t === undefined) return null;
  const at = inPart(p, t), before = all[i - 1], after = all[i + 1];
  if ((before && at - before.at < PICTURE_MIN_S) || (after?.at ?? p.s) - at < PICTURE_MIN_S) return null;
  const word = said?.words.find((w) => Math.abs(w[1] - t) < 0.02)?.[0].replace(/[.,;:!?]+$/, '') ?? '';
  return put(all, i, { ...one.seen, start: { word, t } });
}
/** The pictures with one of them shown longer or shorter; null when it cannot be. */
export function holdPicture(b: Beat, p: Part, files: PictureFile[], i: number, by: number, said?: Said): Seen[] | null {
  const all = requested(b, p), one = all[i];
  if (!one) return null;
  // a part that was chosen to fit the words starts earlier when it shows longer, so all of the clip is there to show
  const free = said && one.seen.placed !== 'hand' && byItself(b, p, said, files, i) ? { ...one.seen, from: 0 } : one.seen;
  const room = Math.min((all[i + 1]?.at ?? p.s) - one.at, secondsOf(files, free));
  const now = one.end - one.at, to = r3(Math.min(room, Math.max(PICTURE_MIN_S, now + by)));
  return Math.abs(to - now) < 0.05 || to < PICTURE_MIN_S ? null : put(all, i, { ...one.seen, hold: to });
}
/** Of several inserts of a file the one whose words are said from second `t` on; the build then keeps to it. */
function insertAt(f: PictureFile, said: Said | undefined, t: number): { insert?: string } {
  const hit = f.fits && insertSaid(f.fits, (said?.words ?? []).filter((w) => w[1] >= t - 0.02).map((w) => w[0]).join(' '));
  return hit ? { insert: hit.insert } : {};
}
/** The pictures with another file in place of one of them, at the same word. */
export function swapPicture(b: Beat, p: Part, i: number, f: PictureFile, said?: Said): Seen[] {
  const all = laidOver(b, p), { seen } = all[i];
  const hold = Math.max(PICTURE_MIN_S, all[i].end - all[i].at);
  return put(all, i, { kind: f.kind, file: f.file, from: 0, hold: r3(f.kind === 'still' ? hold : Math.min(hold, f.seconds || hold)), ...(seen.start && { start: seen.start }), ...insertAt(f, said, seen.start?.t ?? p.t0) });
}
/** New pages need a second. A page being changed can always keep its exact start. */
export function wordsToStart(b: Beat, p: Part, said: Said | undefined, old?: Seen | null): { word: string; t: number }[] {
  const words = (said?.words ?? []).filter((w) => w[1] >= p.t0 - EPS && w[1] < p.t1 - EPS && !b.heard.trims.some(([x, y]) => (w[1] + w[2]) / 2 >= x && (w[1] + w[2]) / 2 <= y));
  const rows = words.map(([w, t]) => ({ word: w.replace(/[.,;:!?]+$/, ''), t }));
  const first = { word: '', t: p.t0 };
  const choices = (rows.length ? rows : [first]).filter((x) => p.s - inPart(p, x.t) >= 1);
  const current = old?.start ?? first;
  if (old && !choices.some((x) => x.t === current.t)) choices.push(current);
  return choices.sort((a, b) => a.t - b.t);
}
/** What a page is called in the storyboard (`shows` in src/rushes/storyboard/pages.py). */
export function pageShows(s: Pick<PageShot, 'title' | 'address' | 'day'>): string {
  let host = 'your screenshot';
  try { host = new URL(s.address).hostname.replace(/^www\./, ''); } catch { /* a screenshot without an address */ }
  return `The page “${upTo(s.title, 80)}” (${host}, ${s.day})`;
}
/** Reframing changes only the chosen picture. A new page replaces the picture on its word. */
export function pageAt(b: Beat, p: Part, s: PageShot, on: { word: string; t: number }, i: number | null = null, most = 6): Seen[] | null {
  const at = inPart(p, on.t), all = laidOver(b, p);
  if (i !== null) {
    const old = all[i]?.seen;
    if (!old) return null;
    const changed = { ...old, file: s.file, shows: pageShows(s) };
    if (on.t === (old.start?.t ?? p.t0)) return put(all, i, changed);
    if (all.some((x, k) => k !== i && Math.abs(x.at - at) < PICTURE_MIN_S) || p.s - at < PICTURE_MIN_S) return null;
    return put(all, i, { ...changed, start: on });
  }
  const rest = all.filter((x) => Math.abs(x.at - at) > 0.02);
  const next = Math.min(p.s, ...rest.filter((x) => x.at > at).map((x) => x.at));
  if (next - at < 1) return null;
  const hold = r3(Math.min(next - at, most));
  return [...rest.map((x) => x.seen), { kind: 'still', file: s.file, from: 0, hold, start: on, shows: pageShows(s) }];
}
/** A part of a page moved and sized the way the server does it (`area_of` in src/rushes/pages.py). */
export function fitArea(page: WebPage, cx: number, cy: number, w: number): number[] {
  const [fw, fh] = page.frame, wide = Math.min(fw, Math.max(fw / page.zoom, w)), h = wide * fh / fw;
  const inside = (v: number, size: number, all: number) => Math.min(Math.max(0, v), Math.max(0, all - size));
  return [inside(cx - wide / 2, wide, page.width), inside(cy - h / 2, h, page.height), wide, h];
}
/** The pictures with one more, on the first word from which there is a second to show it; null when the part is full. */
export function addPicture(b: Beat, p: Part, said: Said | undefined, f: PictureFile, most = 6): Seen[] | null {
  const all = laidOver(b, p);
  const words = edges(b, said).starts.filter((t) => t >= p.t0 - EPS && t < p.t1 - EPS);
  for (const t of words.length ? words : [p.t0]) {
    const at = inPart(p, t), next = Math.min(p.s, ...all.filter((x) => x.at >= at - EPS).map((x) => x.at));
    if (all.some((x) => at >= x.at - EPS && at < x.end - EPS) || next - at < 1) continue;
    const word = said?.words.find((w) => Math.abs(w[1] - t) < 0.02)?.[0].replace(/[.,;:!?]+$/, '') ?? '';
    return [...all.map((x) => x.seen), { kind: f.kind, file: f.file, from: 0, hold: r3(Math.min(next - at, most, f.kind === 'still' ? most : f.seconds || most)), start: { word, t }, ...insertAt(f, said, t) }];
  }
  return null;
}

/** What the style says about this picture. */
const fitFor = (s: Seen, files: PictureFile[]): ClipFit => fitOf(files.find((f) => f.file === s.file), s.start?.word, s.insert);
/** The second of its clip that fits what is said over a picture; null: nothing says which part. */
function fits(b: Beat, p: Part, said: Said | undefined, files: PictureFile[], i: number): number | null {
  const rows = requested(b, p), one = rows[i], f = files.find((x) => x.file === one?.seen.file);
  if (!one || one.seen.kind !== 'clip' || f?.kind !== 'clip' || !f.seconds) return null;
  const shown = Math.min(one.end - one.at, f.seconds), own = one.seen.start?.t;
  if (shown < 0.2 || (one.seen.runs_on && !one.seen.start)) return null; // one that runs on goes on where the part before leaves it
  const next = rows[i + 1], on = next ? 0 : p.on ?? 0;
  const t0 = own !== undefined && own >= p.t0 && own <= p.t1 ? own : heardAt(p, one.at);
  const choose = (seconds: number) => fit(f.seconds, seconds + on, fitFor(one.seen, files), named(said?.times ?? [], t0, heardAt(p, one.at + seconds)));
  return clipWindow(choose, shown, next ? next.at - one.end : 0, f.seconds).first;
}
/** The second of the recording that is heard `s` seconds into a part (`moment` in in_time.py). */
function heardAt(p: Part, s: number): number {
  for (const [a, c] of p.spans) { if (s <= c - a + 1e-6) return a + s; s -= c - a; }
  return p.spans.at(-1)?.[1] ?? s;
}
const byItself = (b: Beat, p: Part, said: Said | undefined, files: PictureFile[], i: number) => {
  const to = fits(b, p, said, files, i);
  return to !== null && Math.abs(to - (laidOver(b, p)[i].seen.from ?? 0)) < 0.06;
};
/** Whether the words may choose another part of the clip: as the edit says (`placed`), else because they chose this one, or
 *  none and it plays from its start. */
const isFree = (b: Beat, p: Part, said: Said | undefined, files: PictureFile[], i: number) => {
  const { placed, from } = laidOver(b, p)[i].seen;
  return placed ? placed === 'words' : Math.abs((fits(b, p, said, files, i) ?? 0) - (from ?? 0)) < 0.06;
};
/** `rows` after picture `i` was added or changed, with the part of its clip that fits the words now. A part somebody chose by
 *  hand stays (`was`: which picture of `b` it was before). */
export function inTime(b: Beat, p: Part, said: Said | undefined, files: PictureFile[], rows: Seen[], i: number, was?: number): Seen[] {
  if (was !== undefined && laidOver(b, p)[was]?.seen.file === rows[i].file && !isFree(b, p, said, files, was)) return rows;
  const order = [...rows].sort((x, y) => (x.start?.t ?? -1) - (y.start?.t ?? -1));
  const [first, ...more] = order;
  const to = fits({ ...b, seen: { ...first, more, otherwise: b.seen?.otherwise ?? b.seen } }, p, said, files, order.indexOf(rows[i]));
  return to === null ? rows : rows.map((s, k) => (k === i ? { ...s, from: to } : s));
}
/** The pictures of a part as an edit holds them. */
const pics = (b: Beat | undefined, p: Part): Seen[] => (b ? laidOver(b, p).map((x) => bare(x.seen)) : []);
const inOrder = (_: string, v: unknown) => (v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1))) : v);
const same = (a: unknown, b: unknown) => JSON.stringify(a, inOrder) === JSON.stringify(b, inOrder);
type Clips = Record<string, Pick<PictureFile, 'seconds' | 'fit' | 'fits'>>;
/** What an edit wrote down about the clips over a part (`known` in in_time.py). */
const knownClips = (entries: Entries, id: string): Clips => (entries[`beats/${id}/fit`] as { fit?: Clips } | undefined)?.fit ?? {};
type Note = [string, number | null, number];
const noteOf = (s: Seen): Note => [s.file!, s.start?.t ?? null, s.from ?? 0];
/** The pictures the words placed, of an edit that does not say it itself (`_noted` in in_time.py). */
const notedIn = (entries: Entries, id: string): Note[] => (entries[`beats/${id}/fit`] as { free?: Note[] } | undefined)?.free ?? [];
const isNoted = (all: Note[], s: Seen) => all.some((x) => same(x, noteOf(s)));
const asFiles = (clips: Clips): PictureFile[] => Object.entries(clips).map(([file, c]) => ({ file, kind: 'clip', of: '', ...c }));
/** What of a file decides which part of it shows; null: nothing does. */
function deciding(f: PictureFile): Clips[string] | null {
  if (f.kind !== 'clip' || !f.seconds) return null;
  const only = ({ run, read, at_s, window, cumulative }: ClipFit = {}): ClipFit => ({ ...(run && { run }), ...(read && { read }), ...(at_s !== undefined && { at_s }), ...(window && { window }), ...(cumulative && { cumulative }) });
  const one = only(f.fit), rows = (f.fits ?? []).map((x) => ({ ...x, fit: only(x.fit) }));
  if (![one, ...rows.map((x) => x.fit)].some((x) => Object.keys(x).length)) return null;
  return { seconds: f.seconds, fit: one, ...(rows.length && { fits: rows }) };
}
const ROUNDED_S = 0.1; // the length of a file nobody looked at yet is only known to a tenth
/** What decides which part of a clip shows, after an edit that knew `old` (`_now` in in_time.py): what the style says no more
 *  does not count, but years that were read in the picture still hold while they cannot be found, not once it was looked at since. */
function afterwards(now: Clips[string] | null, old: Clips[string], f: PictureFile): Clips[string] {
  const c = now ?? { seconds: f.seconds || old.seconds, fit: {} };
  if (f.looked || Math.abs(c.seconds - old.seconds) > ROUNDED_S) return c;
  const still = (fit: ClipFit = {}, was: ClipFit = {}): ClipFit => (was.read && !fit.run ? { ...fit, run: was.run, read: true } : fit);
  return { ...c, fit: still(c.fit, old.fit), ...(c.fits && { fits: c.fits.map((x) => ({ ...x, fit: still(x.fit, (old.fits?.find((o) => o.insert === x.insert) ?? old).fit) })) }) };
}
const says = (c: Pick<PictureFile, 'fit' | 'fits'>) => [c.fit ?? {}, ...(c.fits ?? []).map((x) => x.fit)].some((x) => Object.keys(x).length > 0);
interface State { b: Beat; p: Part; /** The part as it was proposed. */ whole: Part; pics: Seen[] }
function states(doc: BoardDoc, words: Words, entries: Entries): Map<string, State> {
  const rows = (d: BoardDoc, e: Entries) => new Map(resolve(d, words, e).parts.map((p) => [p.id, p]));
  const now = rows(doc, entries), all = rows(pictured(doc, {}), {});
  return new Map(beatsOf(doc).map((b) => [b.id, { b, p: now.get(b.id)!, whole: all.get(b.id)!, pics: pics(b, now.get(b.id)!) }]));
}
/** A part with these pictures over it. */
const under = (b: Beat, [first, ...more]: Seen[]): Beat => ({ ...b, seen: { ...first, more, otherwise: b.seen?.otherwise ?? b.seen } });
/** A storyboard with its edits, each clip from the second that fits the words of its part as it is now. Worked out here every
 *  time and never written down, so nothing can take it for a choice; the same sum as `fitted` in
 *  src/rushes/storyboard/in_time.py, and tests/data/clip-refit.json holds the examples both must agree on. */
export function fitted(doc: BoardDoc, words: Words, entries: Entries): BoardDoc {
  if (!Object.keys(entries).some((k) => /^beats\/[^/]+\/fit$/.test(k))) return goingOn(doc, words, entries);
  const all = states(doc, words, entries);
  const part = (b: Beat): Beat => {
    const files = asFiles(knownClips(entries, b.id)), { p, whole, pics: rows } = all.get(b.id)!, said = words[b.id];
    if (!files.length || !rows.length) return b;
    const chosen = Object.hasOwn(entries, `beats/${b.id}/seen`), beat = under(b, rows), noted = notedIn(entries, b.id);
    const from = rows.map((s, i) => {
      // Rushes placed what it proposed itself, for the whole part; an edit says of each clip whether the words placed it
      const usual = chosen ? null : fits(beat, whole, said, files, i), free = chosen ? (s.placed ? s.placed === 'words' : isNoted(noted, s)) : isFree(beat, whole, said, files, i);
      const to = free ? fits(beat, p, said, files, i) : null;
      return to === null || to === usual ? s.from : to;
    });
    if (rows.every((s, i) => s.from === from[i])) return b;
    let k = 0;
    const put = (s: Seen): Seen => (['clip', 'still', 'screen'].includes(s.kind) && s.file ? { ...s, from: from[k++] } : s);
    const { more, ...first } = b.seen!, one = put(first);
    return { ...b, seen: { ...one, ...(more && { more: more.map(put) }) }, proposed: 'proposed' in b ? b.proposed : b.seen };
  };
  return goingOn({ ...doc, beats: doc.beats.map(part), left_out: doc.left_out.map(part) }, words, entries);
}
/** A picture that runs on into the next part starts there where the one before stops, whatever moved that one, and the speaker
 *  stays over it or not as before, where nobody chose the pictures of that next part (`_going_on` in in_time.py). */
function goingOn(doc: BoardDoc, words: Words, entries: Entries): BoardDoc {
  if (!doc.beats.some((b) => b.seen?.runs_on)) return doc;
  const beats = new Map(doc.beats.map((b) => [b.id, b])), kept = resolve(doc, words, entries).parts.filter((p) => p.keep);
  kept.slice(1).forEach((p, i) => {
    const a = kept[i], one = beats.get(a.id), beat = beats.get(p.id);
    if (a.on === undefined || !one || !beat) return;
    const last = laidOver(one, a).at(-1)!, first = beat.seen!;
    const stops = r3((last.seen.from ?? 0) + Math.min(last.seen.hold || a.s, a.s - last.at));
    const from = first.kind !== 'still' && Math.abs(stops - (first.from ?? 0)) >= 0.06;
    const layout = !Object.hasOwn(entries, `beats/${p.id}/seen`) && last.seen.layout !== first.layout;
    if (!from && !layout) return;
    const { layout: own, ...rest } = first, over = layout ? last.seen.layout : own;
    beats.set(p.id, { ...beat, seen: { ...rest, ...(from && { from: stops }), ...(over && { layout: over }) }, proposed: 'proposed' in beat ? beat.proposed : first });
  });
  return { ...doc, beats: doc.beats.map((b) => beats.get(b.id)!) };
}
/** The pictures an edit lays on a part, each clip with `placed` (`_placed` in in_time.py). `was`: those that showed before, and
 *  whether the words may choose another part of each. */
function placed(b: Beat, p: Part, said: Said | undefined, rows: Seen[], was: { seen: Seen; free: boolean }[], files: PictureFile[]): Seen[] {
  const known = (s: Seen) => s.kind === 'clip' && files.some((f) => f.file === s.file);
  const plain = rows.map((s) => { const { placed: _, ...rest } = s; return files.some((f) => f.file === s.file) ? rest : s; });
  const stays = plain.map((s) => was.findIndex((x) => x.seen.file === s.file && x.seen.start?.t === s.start?.t && x.seen.from === s.from));
  return plain.map((s, i) => {
    if (!known(s)) return s;
    // one that went to another word; not the start of another picture of the same file, which is still there
    const k = stays[i] >= 0 ? stays[i] : was.findIndex((x, n) => !stays.includes(n) && x.seen.file === s.file && x.seen.from === s.from);
    return { ...s, placed: (k >= 0 ? was[k].free : isFree(under(b, plain), p, said, files, i)) ? 'words' : 'hand' };
  });
}
/** What an edit writes down besides itself, so that `fitted` can fit the clips over the parts it shortens, lengthens or lays
 *  pictures on. Never a picture nobody chose. `was` and `now`: the entries before and after it; the same as `follow` in
 *  src/rushes/storyboard/in_time.py. What another version of the storyboard shows is only known to the server. */
export function follow(doc: BoardDoc, words: Words, files: PictureFile[], was: Entries, now: Entries): Change[] {
  const touched = new Set([...Object.keys(was), ...Object.keys(now)].filter((k) => /^beats\/[^/]+\/(start|end|seen)$/.test(k) && !same(was[k], now[k])).map((k) => k.split('/')[1]));
  const runs = doc.beats.some((b) => b.seen?.runs_on || b.proposed?.runs_on);
  if (!touched.size && !runs) return [];
  const first = states(pictured(doc, {}), words, {}), after = states(pictured(doc, now), words, now), before = states(fitted(pictured(doc, was), words, was), words, was);
  // a part whose last picture runs on for another time now, or no more, because of what changed in the next one
  if (runs) for (const [id, x] of after) if (x.p.on !== before.get(id)?.p.on) touched.add(id);
  // and one that was proposed to, with every such change: an undo can bring it back after the next one went
  if (runs && [...Object.keys(was), ...Object.keys(now)].some((k) => /^(beats\/[^/]+\/(start|end|seen|keep)|order\/.+)$/.test(k) && !same(was[k], now[k])))
    for (const [id, x] of first) if (x.p.on !== undefined) touched.add(id);
  const stored = states(pictured(doc, was), words, was);
  const out: Change[] = [];
  for (const id of [...touched].sort()) {
    const old = before.get(id), next = after.get(id), own = first.get(id), entry = `beats/${id}/seen`, said = words[id];
    if (!old || !next || !own) continue;
    const clips: Clips = { ...knownClips(was, id) };
    for (const f of files) { const c = deciding(f), old = clips[f.file]; if (c || old) clips[f.file] = old ? afterwards(c, old, f) : c!; }
    const rows = asFiles(clips);
    if (!rows.length) continue;
    // who placed a clip before is judged by what was known then
    const written = knownClips(was, id), then = asFiles({ ...clips, ...Object.fromEntries(Object.entries(written).filter(([, c]) => says(c))) });
    const lost = (file?: string) => file! in written && !says(then.find((x) => x.file === file)!);
    let noted = notedIn(was, id);
    if (Object.hasOwn(now, entry) && next.pics.length) {
      const [from, on] = Object.hasOwn(was, entry) ? [old, old.p] : [own, own.whole]; // what was proposed was made for the whole part
      const raw = Object.hasOwn(was, entry) ? stored.get(id)!.pics : [];
      const free = from.pics.map((_, i) => (raw.length > 0 && !raw[i].placed && isNoted(noted, raw[i])) || (!raw.length && !Object.hasOwn(was, entry) && lost(from.pics[i].file)) || isFree(under(from.b, from.pics), on, said, then, i));
      for (const [i, s] of raw.entries()) if (free[i] && !s.placed && s.file! in clips && !isNoted(noted, s)) noted = [...noted, noteOf(s)];
      if (!same(was[entry], now[entry])) {
        const got = placed(next.b, next.p, said, next.pics, old.pics.map((seen, i) => ({ seen, free: free[i] })), rows);
        if (!same(got.map(bare), next.pics)) out.push({ entry, to: lay(id, got)[entry] });
      }
    }
    out.push({ entry: `beats/${id}/fit`, to: { fit: clips, ...(noted.length && { free: noted }) } });
  }
  return out;
}
/** Whether somebody chose the pictures of a part: not where only the part of a clip followed a change of the words. */
export function chosenByHand(b: Beat, p: Part, said: Said | undefined, files: PictureFile[], entries: Entries): boolean {
  if (!Object.hasOwn(entries, `beats/${b.id}/seen`)) return false;
  const now = pics(b, p), first = pics({ ...b, seen: b.proposed }, p), what = (rows: Seen[]) => rows.map(({ placed: _, ...s }) => ({ ...s, from: 0 }));
  return !same(what(now), what(first)) || !now.every((s, i) => s.from === first[i].from || (s.runs_on && !s.start) || (s.placed ? s.placed === 'words' : byItself(b, p, said, files, i))) || !now.length;
}
/** The pictures with one of them showing an earlier or a later part of its clip; null when there is no more of it. */
export function shiftPicture(b: Beat, p: Part, files: PictureFile[], i: number, by: -1 | 1): Seen[] | null {
  const all = laidOver(b, p), one = all[i], f = files.find((x) => x.file === one?.seen.file);
  if (!one || one.seen.kind !== 'clip' || !f?.seconds) return null;
  const from = one.seen.from ?? 0, to = r3(Math.max(0, Math.min(f.seconds - (one.end - one.at), from + by * Math.max(0.5, f.seconds / 20))));
  return (to - from) * by < 0.05 ? null : put(all, i, { ...one.seen, from: to, runs_on: undefined }); // somebody chose this part of it
}
/** Whether the speaker stays over a picture: as decided here, else as the style has it for this picture. */
export const speakerStays = (s: Seen, files: PictureFile[]): boolean => (s.layout ?? fitFor(s, files).layout ?? 'screen+cam') === 'screen+cam';
/** The first and the last moment of its clip that shows, and the years there when it runs through some. */
export function partShown(x: Shown, files: PictureFile[], fps?: number | null): { first: number; last: number; years: [number, number] | null } | null {
  if (x.seen.kind !== 'clip' || x.end - x.at < 0.2) return null;
  const f = files.find((y) => y.file === x.seen.file);
  const { first, end } = clipWindow(x.seen.from ?? 0, x.end - x.at, 0, f?.seconds || Infinity);
  const run = fitFor(x.seen, files).run, all = f?.seconds || end;
  const last = Math.max(first, Math.min(end, all) - (fps ? 0.5 / fps : 0));
  if (!run?.length) return { first, last, years: null };
  const year = (t: number) => {
    if (!fps) return yearAt(run, t / all);
    const count = Math.max(1, Math.round(all * fps)), frame = Math.min(count - 1, Math.floor(t * fps + 1e-6));
    if (run.length !== 2) return yearAt(run, frame / count);
    return run[0][1] + Math.floor(frame * (run[1][1] - run[0][1] + 1) / count);
  };
  return { first, last, years: [year(first), year(last)] };
}

/** The clips over every part, `at` and `end` in seconds from the part's own start. As the build lays them, the speaker
 *  never flashes up between two of them: the first runs on as far as its file goes, also into the next part, and the
 *  next one starts early for the rest (src/rushes/storyboard/run_on.py `close`). */
function shownParts(kept: Part[], byId: Map<string, Beat>, files: Record<string, FileInfo>): Shown[][] {
  const all = kept.flatMap((p) => shownOver(byId.get(p.id)!, p).map((x) => ({ seen: x.seen, at: p.from + x.at, end: p.from + x.end })));
  closeGaps(all, (file) => files[file]?.duration);
  return kept.map((p) => all.filter((x) => x.end > p.from + EPS && x.at < p.from + p.s - EPS).map((x) => ({ seen: x.seen, at: r3(x.at - p.from), end: r3(x.end - p.from) })));
}

function closeGaps(all: Shown[], duration: (file: string) => number | undefined) {
  all.forEach((a, i) => {
    const b = all[i + 1], gap = b ? b.at - a.end : 0;
    if (gap <= EPS || gap >= FLASH_S) return;
    const length = a.seen.kind === 'still' ? Infinity : duration(a.seen.file ?? '') ?? Infinity;
    const { first, end } = clipWindow(a.seen.from ?? 0, a.end - a.at, gap, length);
    a.end = b.at = r3(Math.max(a.end, Math.min(b.at, a.at + end - first)));
    const from = b.seen.from ?? 0, over = b.seen.kind === 'still' ? 0 : from + b.end - b.at - (duration(b.seen.file ?? '') ?? Infinity);
    if (over > 1e-6) b.seen = { ...b.seen, from: Math.max(0, from - over) };
  });
}

/** The still that stands for a part on its card. */
export function posterOf(b: Beat, p: Part): { file: string; at: number } {
  const over = shownOver(b, p)[0];
  if (over?.seen.file) return { file: over.seen.file, at: (over.seen.from ?? 0) + Math.min(1.5, (over.seen.hold ?? 3) / 2) };
  // the same picture while a part is shortened, as long as that moment is still in it
  const own = b.at.t0 + Math.min(1, (b.at.t1 - b.at.t0) / 2);
  return { file: b.at.file, at: own >= p.t0 && own <= p.t1 ? own : p.t0 + Math.min(1, (p.t1 - p.t0) / 2) };
}

/** The board as the player draws it: every part cut from the light copies, in output time. */
export function playBoard(doc: BoardDoc, now: Resolved, answer: Pick<BoardAnswer, 'files' | 'captions' | 'caption_fonts' | 'scenes'> & Partial<Pick<BoardAnswer, 'words' | 'type' | 'frame'>>, media: Media, sound: Heard | null = null): PlayBoard {
  const byId = new Map(beatsOf(doc).map((b) => [b.id, b]));
  const { files } = answer;
  const kept = now.parts.filter((p) => p.keep);
  const first = files[byId.get(kept[0]?.id ?? '')?.at.file ?? ''] ?? Object.values(files)[0];
  const sources: Record<string, Source> = {};
  for (const [name, f] of Object.entries(files)) {
    sources[name] = { light: f.light.map((there, i) => (there ? media.light(f.key, i) : undefined)) as string[], chunk: 30, voice: f.voice ? media.voice(f.key) : undefined };
  }
  const shots: Shot[] = [];
  const inserts: PlayBoard['inserts'] = [];
  const cards: Card[] = [];
  const captions: NonNullable<PlayBoard['captions']> = [];
  const style = answer.type?.fonts && media.font ? answer.type : undefined; // the frame the words were placed in is the video's own
  const blocks: PlacedBlock[] = [];
  const width = answer.frame?.width ?? style?.width ?? (first?.width || 1920);
  const height = answer.frame?.height ?? style?.height ?? (first?.height || 1080);
  const tall = height > width;
  const picture = (file: string, from: number): Shot['picture'] => {
    const f = files[file];
    if (f?.kind === 'still') return { kind: 'still', url: media.still(f.key, 0) };
    if (f && f.kind !== 'video') return { kind: 'still' };
    return { kind: 'video', source: file, from: Math.max(0, from), still: f && media.still(f.key, Math.min(from, Math.max(0, f.duration - (f.fps ? 0.5 / f.fps : 0)))) };
  };
  const over_ = shownParts(kept, byId, files);
  kept.forEach((p, i) => {
    const b = byId.get(p.id)!;
    const over = over_[i];
    // the picture changes where a clip begins or ends, and where a pause is taken out
    const cuts = new Set([0, p.s]);
    for (const x of over) cuts.add(r3(x.at)).add(r3(x.end));
    let s = 0;
    const starts = p.spans.map(([a, c]) => {
      const at = s;
      s = r3(s + c - a);
      cuts.add(at);
      return { at, end: s, from: a };
    });
    const row = [...cuts].filter((c) => c >= 0 && c <= p.s).sort((x, y) => x - y);
    let last: Shown | null | undefined;
    const push = (p.camera ?? b.camera?.kind) === 'push-in';
    row.forEach((at, k) => {
      const end = row[k + 1];
      if (end === undefined || end - at < 0.02) return;
      const span = starts.find((x) => at >= x.at - EPS && at < x.end - EPS) ?? starts[starts.length - 1];
      const from = span.from + at - span.at;
      const clipNow = over.find((x) => at >= x.at - EPS && at < x.end - EPS) ?? null;
      const shot: Shot = {
        at: p.from + at, dur: end - at, voice: files[b.at.file]?.voice ? { source: b.at.file, from } : undefined,
        picture: clipNow?.seen.file ? picture(clipNow.seen.file, (clipNow.seen.from ?? 0) + (at - clipNow.at)) : picture(b.at.file, from),
      };
      const file = shot.picture.source && files[shot.picture.source];
      const filter = file && media.filter?.(file.key);
      if (filter) shot.draw = { filter };
      if (shots.length && last === undefined) shot.join = clipNow && clipNow.at < -EPS ? undefined : JOINS[kept[i - 1]?.join ?? ''];
      else if (last !== undefined && last !== clipNow) shot.join = { style: 'dissolve', s: 0.3 };
      if (style && !clipNow) shot.speaker = true;
      if (push && !clipNow) shot.camera = { from: [1 + 0.08 * (at / p.s), 0, 0], to: [1 + 0.08 * (end / p.s), 0, 0] };
      shots.push(shot);
      last = clipNow;
    });
    if (b.seen?.kind === 'missing') {
      const at = b.seen.start ? Math.min(inPart(p, b.seen.start.t), Math.max(0, p.s - 1.5)) : 0;
      const dur = Math.min(p.s - at, Math.max(1.5, b.seen.hold ?? 3));
      inserts.push({ at: p.from + at, dur, picture: { kind: 'missing', say: view(b.seen) }, box: tall ? [0.08, 0.06, 0.84, 0.2] : [0.16, 0.04, 0.68, 0.14] });
    }
    for (const c of b.cards ?? []) {
      const at = c.t !== undefined ? inPart(p, c.t) : c.kind === 'callout' ? Math.min(0.6, p.s / 4) : c.kind === 'end-card' ? Math.max(0, p.s - 3) : 0;
      // the title card says the board's title, also after the title was changed
      cards.push({ at: p.from + at, dur: Math.min(p.s - at, c.kind === 'callout' ? 2.5 : 3), title: c.text, text: c.sub || undefined, look: c.kind === 'callout' ? 'callout' : 'title', box: c.kind === 'callout' ? [0.06, 0.6, 0.88, 0.16] : [0, 0.5, 1, 0.34] });
    }
    for (const g of (style && answer.words?.[p.id]?.type) || []) {
      const at = Math.max(p.from, p.from + inPart(p, g.t) + (g.late ?? 0));
      if (g.t < p.t0 - EPS || g.t1 > p.t1 + EPS) continue; // shortened since: placed anew in a moment
      blocks.push({ ...g, at, dur: Math.min(g.dur, now.seconds - at), from: p.from, to: p.from + p.s });
    }
    const face = answer.caption_fonts?.[b.at.file];
    const family = face?.key ? media.captionFont?.(face.key) : undefined;
    for (const [a, c, text, said] of answer.captions[p.id] ?? []) {
      if (face && !family) continue;
      if (c <= p.t0 + EPS || a >= p.t1 - EPS) continue;
      const at = inPart(p, Math.max(a, p.t0));
      const end = inPart(p, Math.min(c, p.t1));
      if (end - at > 0.05) captions.push({
        at: p.from + at, dur: end - at, lines: text.split('\n'), starts: said?.map((t) => p.from + inPart(p, Math.max(p.t0, Math.min(t, p.t1)))),
        ...(face && { family, lang: face.lang, rtl: face.rtl }),
        y: tall ? 0.708 : 0.879, size: tall ? 0.046 : 0.064,
      });
    }
  });
  const end = kept.length ? kept[kept.length - 1].from + kept[kept.length - 1].s : 0;
  const scenes = (answer.scenes ?? []).flatMap(({ part, at, dur, score, film }) => {
    const p = kept.find((x) => x.id === part);
    if (p && film && film.at < p.s) {
      const source = `scene ${film.key}`;
      sources[source] = { light: [media.light(film.key, 0)], chunk: 30 };
      inserts.push({ at: p.from + film.at, dur: Math.min(film.dur, end - p.from - film.at), picture: { kind: 'video', source, from: 0 } });
      return [];
    }
    return p && at < p.s ? [{ at: p.from + at, dur: Math.min(dur, end - p.from - at), score }] : []; // cut since: the next answer has it right
  });
  const music = sound && sound.music !== 'none' && media.music ? { url: media.music(sound.music), gain: MUSIC_GAIN * sound.level, under: 0.3 } : undefined;
  // A drawn scene fills the frame: its words stay with the captions, also until the blocks are placed anew.
  const seen = blocks.filter((b) => !scenes.some((s) => s.at < b.at + b.dur && b.at < s.at + s.dur));
  const type = style && seen.length ? { style, blocks: seen, fonts: { small: media.font!(style.fonts, 'small'), big: media.font!(style.fonts, 'big') } } : undefined;
  return { ...(type && { type }), music, width, height, fps: first?.fps || 30, sources, shots, inserts, cards, captions, scenes };
}

// ---- history ----

/** The part an operation is about, if it is about one. */
export function partOf(row: Operation): string | null {
  if (!('set' in row)) return null;
  for (const { entry } of row.set) if (/^(beats|order)\//.test(entry)) return entry.split('/')[1];
  return null;
}
/** An edit made here: not the note of which version the first edit was made on, and nothing another part of Rushes wrote. */
export const listed = (row: Operation): boolean => 'set' in row && !!row.say && row.set.some((c) => c.entry === 'title' || /^storyboard\/|^order\/|^beats\/[^/]+\/(keep|start|end|camera|seen|plugin|type@\d+)$|^offers\/|^strategy\//.test(c.entry));

/** What the next Undo takes back and the next Redo brings back, as operation ids to undo. */
export function nextSteps(rows: Operation[], undone: string[]): { undo: string | null; redo: string | null } {
  const off = new Set(undone);
  const undo = rows.filter((r) => listed(r) && !off.has(r.op)).at(-1)?.op ?? null;
  const byId = new Map(rows.map((r) => [r.op, r]));
  let redo: string | null = null;
  for (const r of [...rows].reverse()) {
    if (off.has(r.op)) continue;
    const targets = undoes(r).map((op) => byId.get(op));
    if (!targets.length) {
      if (listed(r)) break; // something new was done since: there is nothing ahead any more
      continue;
    }
    if (targets.some((x) => x && listed(x))) {
      redo = r.op;
      break;
    }
  }
  return { undo, redo };
}
