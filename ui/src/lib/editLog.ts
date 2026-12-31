/** In-memory replay of rushes.edit_log/1. Shared cases live in tests/data/edit-log-examples.json. */
import { pluginNames } from './plugins';

export type Entries = Record<string, unknown>;
export type Change = { entry: string } & ({ to: unknown } | { drop: true });
export type Operation = {
  schema: 'rushes.edit_log/1';
  op: string;
  by: 'person' | 'agent' | 'model' | 'profile' | 'file';
  at: string;
  say?: string;
} & ({ set: Change[]; needs?: string[]; lists?: Record<string, string[]> } | { undo: string | string[] } | { name: string });
/** The operations a row undoes: none for a change or a name. */
export const undoes = (row: Operation): string[] => ('undo' in row ? (typeof row.undo === 'string' ? [row.undo] : row.undo) : []);

/** The operations that an undo in force took back. */
export function outOfForce(rows: readonly { op: string; undo?: string | string[] }[]): Set<string> {
  const off = new Set<string>();
  for (const row of [...rows].reverse()) if (!off.has(row.op)) for (const op of [row.undo ?? []].flat()) off.add(op);
  return off;
}

const setsBoard = (row: Operation) => 'set' in row && row.set.some((c) => c.entry.startsWith('storyboard/'));
const OWN = /^(brief|sound|title|(storyboard|strategy|offers|beats|order|joins|needs|files)\/.*)$/;

/** What to undo, row by row, so that `op` counts again and everything else stays as it is: `put_back` of edit_history.py,
 *  held to the same cases (tests/data/edit-log-examples.json). */
export function putBack(rows: readonly Operation[], op: string): string[][] {
  const changes = rows.filter((r) => !undoes(r).length).map((r) => r.op);
  const now = outOfForce(rows);
  const want = new Set([...changes.filter((k) => !now.has(k)), op]);
  const at = rows.findIndex((r) => r.op === op);
  const row = rows[at];
  if (row && 'set' in row && row.set.some((c) => OWN.test(c.entry))) {
    const note = rows.slice(0, at).filter(setsBoard).at(-1);
    if (note && 'set' in note && !note.say && note.set.every((c) => c.entry.startsWith('storyboard/'))) want.add(note.op); // which version it was made on goes with the edit
  }
  const lift: string[] = [];
  const hold: string[] = [];
  for (;;) {
    const made = [hold, lift].filter((k) => k.length);
    const off = outOfForce([...rows, ...made.map((undo, n) => ({ op: `trial ${n}`, undo }))]);
    const above = rows.filter((r) => !off.has(r.op) && undoes(r).some((k) => want.has(k) && off.has(k))).map((r) => r.op);
    const others = changes.filter((k) => !off.has(k) && !want.has(k));
    if (!above.length && !others.length) return made;
    lift.push(...above);
    hold.push(...others);
  }
}

export interface EditState {
  entries: Entries;
  undone: string[];
  /** Missing entries, by operation id. */
  waiting: Record<string, string[]>;
  /** For each edit changed again later, which edit now wins each entry. */
  changed: Record<string, Record<string, string>>;
  order: string[];
}

export const ENTRY = /^(brief|sound|title|cold_open|thumbnail|(storyboard|strategy|offers|beats|order|joins|needs|files|cut|keep|keep_trims|cut_words|cut_spans|keep_spans|chapters|redact|overlays|shorts|captions|moves|graphics|profile|broll|cards|layout|takes|scenes|type)\/\S.*)$/;
/** Written with an edit, by Rushes: two edits that both write it do not meet there (`AUTOMATIC` in edit_log.py). */
const automatic = /^beats\/[^/]+\/fit$/;
const name = (v: unknown): v is string => typeof v === 'string' && /\S/.test(v);
const key = (v: unknown): v is string => name(v) && ENTRY.test(v);
const number = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

/** What is laid over a part: a picture and the ones after it (`more`); `{kind: 'filmed'}` for none. */
function pictures(v: unknown): boolean {
  const { more = [], ...first } = (v && typeof v === 'object' ? v : {}) as Entries;
  if (first.kind === 'filmed') return Object.keys(v as Entries).length === 1;
  return Array.isArray(more) && more.length < 20 && [first, ...more].every(picture);
}
/** One picture, by the bare name of its file. */
function picture(v: unknown): boolean {
  const s = (v && typeof v === 'object' ? v : {}) as Entries;
  return !('more' in s) && ['clip', 'still', 'screen'].includes(s.kind as string) && name(s.file) && !/^\.|[/\\\0]/.test(s.file)
    && number(s.from) && s.from >= 0 && number(s.hold) && s.hold > 0;
}

function checkValue(k: string, value: unknown) {
  const row = (value && typeof value === 'object' && !Array.isArray(value) ? value : {}) as Entries;
  const section = k.split('/', 1)[0];
  function valid() {
    if (/^beats\/[^/]+\/plugin$/.test(k)) {
      if (typeof row.id !== 'string' || !pluginNames.has(row.id)) return false;
      if (!['use', 'scene', 'video', 'always'].includes(row.decision as string)) return false;
      if ('fallback' in row && row.fallback !== 'recording' && row.fallback !== 'stop') return false;
      // A choice being sent has no hashes. The server supplies both when it accepts Use.
      const extra = Object.keys(row).filter(k => !['id', 'decision', 'fallback'].includes(k));
      return !extra.length || (row.decision === 'use' && extra.length === 2
        && extra.every(k => ['files_sha256', 'offer_sha256'].includes(k) && typeof row[k] === 'string' && /^[0-9a-f]{64}$/.test(row[k])));
    }
    switch (section) {
      case 'order': return number(row.rank);
      case 'beats': return ('keep' in row || 't0' in row || 't1' in row || 'camera' in row || 'seen' in row || 'type' in row || 'fit' in row)
        && (!('fit' in row) || (!!row.fit && typeof row.fit === 'object' && !Array.isArray(row.fit) && Object.keys(row.fit).length > 0))
        && (!('seen' in row) || pictures(row.seen))
        && (!('type' in row) || (!!row.type && typeof row.type === 'object' && !Array.isArray(row.type) && Object.keys(row.type).length > 0))
        && (!('camera' in row) || row.camera === 'push-in' || row.camera === 'still')
        && (!('keep' in row) || typeof row.keep === 'boolean')
        && ['t0', 't1'].every(f => !(f in row) || (number(row[f]) && row[f] >= 0));
      case 'sound': return Object.keys(row).length > 0 && Object.keys(row).every(k => k === 'music' || k === 'place')
        && (!('place' in row) || row.place === 'up' || row.place === 'down')
        && (!('music' in row) || ['none', 'calm', 'warm', 'upbeat', 'focus'].includes(row.music as string));
      case 'brief': return typeof value === 'string';
      case 'title': return name(value);
      case 'storyboard': return typeof row.rev === 'string' && row.rev.length > 0;
      case 'offers': return Object.keys(row).length === 1 && row.left === true;
      case 'strategy': return name(row.choice) && (row.by === 'person' || row.by === 'agent' || row.by === 'rushes');
      case 'files': return ['talk', 'camera', 'screen', 'footage', 'music', 'ignore'].includes(row.role as string);
      case 'joins': return typeof row.style === 'string' && number(row.s) && row.s >= 0;
      case 'needs': return typeof row.say === 'string' && number(row.hold) && row.hold > 0;
      case 'cut':
      case 'keep': return Number.isInteger(value) && k === section + '/' + value;
      case 'cut_spans':
      case 'keep_spans': return typeof value === 'string' && /^[A-Za-z0-9_-]+:\d+-\d+$/.test(value);
      case 'keep_trims': return typeof value === 'string' && value.startsWith('trim:');
      case 'cut_words': return typeof value === 'string' && /^word:[A-Za-z0-9_-]+:\d+-\d+$/.test(value);
      case 'cold_open': return value === 'off' || (number(value) && Number.isInteger(value) && value >= 0);
      case 'thumbnail': return value !== null && typeof value === 'object' && !Array.isArray(value);
      case 'captions': return ('text' in row || 'hide' in row || 't' in row)
        && (!('hide' in row) || typeof row.hide === 'boolean')
        && (!('text' in row) || (typeof row.text === 'string' && row.text.length > 0));
      case 'profile': return value !== undefined;
      default: return Object.keys(row).length > 0;
    }
  }
  if (!key(k) || !valid()) throw new Error('Invalid edit for ' + k);
}

const fields = new Set(['schema', 'op', 'by', 'at', 'say', 'set', 'needs', 'undo', 'lists', 'name']);
function check(row: Operation, seen: Set<string>) {
  if (row.schema !== 'rushes.edit_log/1' || !name(row.op) || seen.has(row.op)
    || !['person', 'agent', 'model', 'profile', 'file'].includes(row.by)
    || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$/.test(row.at)
    || !Number.isFinite(Date.parse(row.at)) || ('say' in row && !name(row.say))
    || Object.keys(row).some(k => !fields.has(k))) throw new Error('Invalid edit record.');
  if ('undo' in row) {
    const targets = undoes(row);
    if ('set' in row || 'needs' in row || 'lists' in row || 'name' in row || !targets.length || new Set(targets).size !== targets.length
      || !targets.every(op => seen.has(op))) throw new Error('Invalid undo.');
  } else if ('name' in row) {
    if ('set' in row || 'needs' in row || 'lists' in row || !name(row.name)) throw new Error('Invalid name.');
  } else {
    if (!Array.isArray(row.set) || (!row.set.length && !row.lists) || ('needs' in row && (!Array.isArray(row.needs)
      || !row.needs.every(key) || new Set(row.needs).size !== row.needs.length))) throw new Error('Invalid edit.');
    const keys = new Set<string>();
    for (const change of row.set) {
      if (!key(change.entry) || keys.has(change.entry) || Object.keys(change).length !== 2) throw new Error('Invalid entry.');
      keys.add(change.entry);
      if ('to' in change) checkValue(change.entry, change.to);
      else if (change.drop !== true) throw new Error('Missing edit value.');
    }
  }
  seen.add(row.op);
}

/** Resolve undo backwards, then apply whole groups in order. Entry values are shared read-only. */
export function addUp(start: Entries, rows: readonly Operation[]): EditState {
  for (const [k, v] of Object.entries(start)) checkValue(k, v);
  const seen = new Set<string>();
  for (const row of rows) check(row, seen);
  const off = outOfForce(rows);

  const entries = { ...start };
  const waiting: EditState['waiting'] = Object.create(null);
  const changed: EditState['changed'] = Object.create(null);
  const undone: string[] = [];
  const winners = new Map<string, number>();
  rows.forEach((row, i) => {
    if (off.has(row.op)) undone.push(row.op);
    else if ('set' in row) {
      const missing = row.needs?.filter(k => !Object.hasOwn(entries, k));
      if (missing?.length) {
        waiting[row.op] = missing;
        return;
      }
      for (const change of row.set) {
        if ('drop' in change) delete entries[change.entry];
        else entries[change.entry] = change.to;
        winners.set(change.entry, i);
      }
      for (const [section, keys] of Object.entries(row.lists ?? {})) {
        const place = (k: string) => { const at = keys.indexOf(k); return at < 0 ? keys.length : at; };
        const mine = Object.keys(entries).filter(k => k.split('/', 1)[0] === section).sort((a, b) => place(a) - place(b));
        for (const k of mine) { const v = entries[k]; delete entries[k]; entries[k] = v; }
      }
    }
  });
  rows.forEach((row, i) => {
    if ('set' in row) for (const { entry } of row.set) {
      const later = winners.get(entry);
      if (later !== undefined && later > i && !automatic.test(entry)) (changed[row.op] ??= {})[entry] = rows[later].op;
    }
  });
  const ranks = Object.entries(entries).filter(([k]) => k.startsWith('order/'))
    .map(([k, v]) => ({ id: k.slice(6), rank: (v as { rank: number }).rank }));
  ranks.sort((a, b) => a.rank - b.rank || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  return { entries, waiting, changed, undone, order: ranks.map(r => r.id) };
}

// What an entry is called when nobody knows its own name: never the key itself. The same words as edit_log.py.
const PLAIN: Record<string, string> = {
  beats: 'a part of the video', order: 'the place of a part', title: 'the title', brief: 'what the video is for',
  storyboard: 'the storyboard you see', thumbnail: 'the thumbnail', captions: 'a caption', cut: 'a cut',
  keep: 'a sentence that stays', keep_trims: 'a word that stays', cut_words: 'a word taken out', cut_spans: 'a part left out', keep_spans: 'a part put in', chapters: 'a chapter', joins: 'how two parts join',
  needs: 'a missing shot', files: 'what a file is for', graphics: 'a text on the picture', overlays: 'a text on the picture',
  cards: 'a card', moves: 'a camera move', layout: 'the layout', broll: 'a clip over the voice', profile: 'a taste setting',
  redact: 'a hidden area', shorts: 'a short', takes: 'the choice of a take', cold_open: 'the opening',
  scenes: 'a drawn scene', type: 'words shown large', strategy: 'a decision about the whole video', sound: 'the music and the sound of the place',
  offers: 'a picture you were offered',
};
export type Names = Record<string, string>;

/** An entry in words a person knows. `names`: beat id to what the page calls that part. */
export function plain(k: string, names: Names = {}): string {
  const [section, id = '', what = ''] = k.split('/');
  if (names[id] && (section === 'beats' || section === 'order')) {
    const leads: Names = { start: 'the start of ', end: 'the end of ', camera: 'the camera in ', seen: 'the picture on ', type: 'the large type in ', plugin: 'the plugin in ' };
    const lead = section === 'order' ? 'the place of ' : leads[what.split('@')[0]] ?? '';
    return `${lead}\u201c${names[id]}\u201d`;
  }
  return PLAIN[section] ?? 'something else';
}

/** Why an edit is not in force, in plain words. `say`: operation id to what History calls it. */
export function reasons(state: EditState, op: string, names: Names = {}, say: Names = {}): string[] {
  const result = (state.waiting[op] ?? []).map((k) => Object.hasOwn(state.entries, k)
    ? 'Waiting: the change it was made on is undone. Put that one back to see it.' // there again by a later change
    : `Waiting: ${plain(k, names)} is not in the video now.`);
  for (const [k, winner] of Object.entries(state.changed[op] ?? {})) {
    const what = plain(k, names);
    result.push(`${what[0].toUpperCase()}${what.slice(1)} was changed again later${say[winner] ? `: ${say[winner]}` : ''}.`);
  }
  return result;
}

/** Whether a later change in force needs what `op` set, or changed the same again: then the undo is a question. */
export function leanedOn(rows: readonly Operation[], undone: readonly string[], op: string): boolean {
  const at = rows.findIndex((r) => r.op === op);
  const row = rows[at];
  if (!row || !('set' in row)) return false;
  const mine = new Set(row.set.map((c) => c.entry).filter((k) => !automatic.test(k)));
  return rows.slice(at + 1).some((r) => 'set' in r && !undone.includes(r.op)
    && (r.set.some((c) => mine.has(c.entry)) || !!r.needs?.some((k) => mine.has(k))));
}
