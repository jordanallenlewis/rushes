// A picture of numbers on a part of the storyboard (#1098, src/rushes/scenes/numbers): the document as the form edits it.
import type { Score } from './scenePlayer';

export interface Mark { x: string | number; label?: string; name?: string; word?: string; t?: number }
export interface Group { from: string | number; to: string | number; label?: string; word?: string; t?: number }
export interface NumbersDoc {
  kind: string; file: string; title: string; source: string; sha256?: string;
  x?: string; y?: string[]; lat?: string; lon?: string; name?: string; reach?: string; from?: string | number; to?: string | number;
  note?: string; unit?: string | string[]; decimals?: number; marks?: Mark[]; groups?: Group[]; stay?: number; trail?: boolean;
  start?: { word?: string; t?: number }; decimal?: string; letters?: string;
}
/** A number that can be read in two ways: where it stands, and what it is with a decimal point and with a decimal comma. */
export interface Asks { line: number; text: string; cell: string; point: string; comma: string }
export interface Column { name: string; kind: 'number' | 'date' | 'text'; least?: number; most?: number; unit?: string; asks?: Asks }
export interface TableInfo { file: string; problem?: string; rows?: number; columns?: Column[]; first?: string[][]; letters?: Record<string, string>; found?: Found }
/** The columns a picture takes when nobody names them. `unsure`: called like a place, and maybe none ("Long" beside "Short"). */
export interface Found { x?: string; y?: string; lat?: string; lon?: string; places?: string[]; unsure?: string[] }
export interface NumbersRow { file: string; t: number; until: number; scene: { data: NumbersDoc } }
export interface NumbersAnswer { tables: TableInfo[]; parts: Record<string, { entry: string; t: number; until?: number; data: NumbersDoc; problem: string }[]> }
export type NewTable = { name: string; base64: string } | { text: string };
export interface NumbersTry {
  tables: TableInfo[]; file?: string; entry?: string; row?: NumbersRow; drop?: string[]; by?: string;
  scene?: { score: Score } | null;
}

export const KINDS: [string, string][] = [
  ['bars', 'Bars'], ['lines', 'Lines'], ['record', 'Highest so far'], ['averages', 'Two averages'], ['map', 'Map'], ['globe', 'Globe'],
];
export const kindName = (kind: string) => KINDS.find(([k]) => k === kind)?.[1] ?? 'A picture';
export const onMap = (kind: string) => kind === 'map' || kind === 'globe';

/** What was read in a column of numbers, to look at before anything is drawn. */
export function readIn(c: Column): string {
  if (c.kind !== 'number' || c.least === undefined || c.most === undefined) return c.name;
  const say = (v: number) => v.toLocaleString('en', { maximumSignificantDigits: 12, useGrouping: Math.abs(v) >= 10_000 });
  return `${c.name} (${say(c.least)} to ${say(c.most)}${c.unit ? ` ${c.unit}` : ''})`;
}

/** The bytes of a file as they are: which letters it is written in is for the server to find out. */
export async function bytes(file: Blob): Promise<string> {
  const all = new Uint8Array(await file.arrayBuffer());
  let out = '';
  for (let i = 0; i < all.length; i += 0x8000) out += String.fromCharCode(...all.subarray(i, i + 0x8000));
  return btoa(out);
}

/** The column rows are drawn from when nobody names one, as the server takes it: never the place on a map, and none when it is
 * not sure which one is meant. */
export function firstOf(table?: TableInfo, x = table?.found ? table.found.x : table?.columns?.[0]?.name): string | undefined {
  const { lat, lon, places = [], unsure = [] } = table?.found ?? {};
  const able = (table?.columns ?? []).filter((c) => c.kind === 'number' && ![x, lat, lon, ...places].includes(c.name));
  return able.length > 1 && unsure.includes(able[0].name) ? undefined : able[0]?.name;
}

/** A first document for somebody who fills in the fields instead of asking in words. */
export function blank(table: TableInfo): NumbersDoc {
  const { x, y: first } = table.found ?? {};
  const y = first ?? firstOf(table);
  return { kind: 'bars', file: table.file, title: titled(y ? [y] : []), source: '', ...(x && { x }), ...(y && { y: [y] }) };
}

/** Another column orders the rows: it is not drawn as well. */
export function orderedBy(doc: NumbersDoc, x: string, table?: TableInfo): NumbersDoc {
  const y = (doc.y ?? []).filter((c) => c !== x);
  const next = firstOf(table, x);
  return drawing({ ...doc, x }, y.length || onMap(doc.kind) || !next ? y : [next]);
}

const NO_TITLE = 'Numbers';
const titled = (y: string[] = []) => y.join(' and ').slice(0, 60) || NO_TITLE;
/** Whether the title only names the columns, or none yet: it goes with what is drawn. */
const named = (doc: NumbersDoc, y?: string[]) => [NO_TITLE, titled(y)].some((t) => t.toLowerCase() === doc.title.toLowerCase());
/** Other columns are drawn, and each keeps the unit it had. */
export function drawing(doc: NumbersDoc, y: string[]): NumbersDoc {
  const title = named(doc, doc.y) ? titled(y) : doc.title;
  const units = y.map((c) => { const n = doc.y?.indexOf(c) ?? -1; return n < 0 ? '' : unitOf(doc, n); });
  return { ...doc, title, y: y.length ? y : undefined, unit: y.length > 1 ? units : units[0] };
}
export const unitOf = (doc: NumbersDoc, n: number): string => (Array.isArray(doc.unit) ? doc.unit[n] : n === 0 || (doc.y?.length ?? 0) > 1 ? doc.unit : '') ?? '';
export function withUnit(doc: NumbersDoc, n: number, unit: string): NumbersDoc {
  const many = doc.y?.length ?? 0;
  return { ...doc, unit: many > 1 ? doc.y!.map((_, k) => (k === n ? unit : unitOf(doc, k))) : unit };
}

/** What a kind has no use for goes when another one is chosen: the server refuses it. After a map, rows draw what they drew
 * `before` it again. */
export function ofKind(doc: NumbersDoc, kind: string, table?: TableInfo, before?: NumbersDoc | null): NumbersDoc {
  const out: NumbersDoc = { ...doc, kind };
  if (!onMap(kind)) {
    const first = firstOf(table, out.x);
    if (!out.y?.length && before?.y?.length && !before.y.includes(out.x ?? '')) { out.y = before.y; out.unit = before.unit; }
    else if (!out.y?.length && first) out.y = [first];
    if (out.y?.length && named(out, before?.y)) out.title = titled(out.y);
  }
  if (kind !== 'averages') delete out.groups;
  else {
    delete out.marks;
    out.groups ??= [{ from: '', to: '' }, { from: '', to: '' }];
  }
  if (!onMap(kind)) for (const k of ['lat', 'lon', 'name', 'reach', 'stay', 'trail'] as const) delete out[k];
  if (kind !== 'globe') delete out.reach;
  else if (out.marks) out.marks = out.marks.slice(0, 1);
  if (onMap(kind) && !onMap(doc.kind)) { if (named(doc, doc.y)) out.title = NO_TITLE; delete out.y; delete out.unit; }
  if (kind === 'lines' || (out.y?.length ?? 0) < 2) return out;
  return drawing(out, out.y!.slice(0, 1));
}

/** The document as it is sent: without empty fields and the ones of rows that are not filled in yet. */
export function tidy(doc: NumbersDoc): NumbersDoc {
  const full = (v: unknown) => v !== undefined && v !== '' && !(Array.isArray(v) && !v.length);
  const clean = <T extends object>(o: T): T => Object.fromEntries(Object.entries(o).filter(([, v]) => full(v))) as T;
  const out = clean({ ...doc, marks: doc.marks?.filter((m) => full(m.x)).map(clean) });
  if (doc.groups) out.groups = doc.groups.map(clean);
  if (Array.isArray(out.unit) && out.unit.every((u) => !u.trim())) delete out.unit;
  delete out.sha256; // the server writes the one of the file it drew
  return out;
}
