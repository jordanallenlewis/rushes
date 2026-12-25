// A picture of numbers on a part of the storyboard (#1098, src/rushes/scenes/numbers): the document as the form edits it.
import type { Score } from './scenePlayer';

export interface Mark { x: string | number; label?: string; name?: string; word?: string; t?: number }
export interface Group { from: string | number; to: string | number; label?: string; word?: string; t?: number }
export interface NumbersDoc {
  kind: string; file: string; title: string; source: string; sha256?: string;
  x?: string; y?: string[]; lat?: string; lon?: string; name?: string; reach?: string; from?: string | number; to?: string | number;
  note?: string; unit?: string; decimals?: number; marks?: Mark[]; groups?: Group[]; stay?: number; trail?: boolean;
  start?: { word?: string; t?: number }; decimal?: string; letters?: string;
}
/** A number that can be read in two ways: where it stands, and what it is with a decimal point and with a decimal comma. */
export interface Asks { line: number; text: string; cell: string; point: string; comma: string }
export interface Column { name: string; kind: 'number' | 'date' | 'text'; least?: number; most?: number; unit?: string; asks?: Asks }
export interface TableInfo { file: string; problem?: string; rows?: number; columns?: Column[]; first?: string[][]; letters?: Record<string, string> }
export interface NumbersRow { file: string; t: number; until: number; scene: { data: NumbersDoc } }
export interface NumbersAnswer { tables: TableInfo[]; parts: Record<string, { entry: string; t: number; until?: number; data: NumbersDoc; problem: string }[]> }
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

/** A first document for somebody who fills in the fields instead of asking in words. */
export function blank(table: TableInfo): NumbersDoc {
  const numbers = (table.columns ?? []).slice(1).filter((c) => c.kind === 'number');
  return { kind: 'bars', file: table.file, title: numbers[0]?.name ?? 'Numbers', source: '', ...(numbers.length ? { y: [numbers[0].name] } : {}) };
}

/** What a kind has no use for goes when another one is chosen: the server refuses it. */
export function ofKind(doc: NumbersDoc, kind: string): NumbersDoc {
  const out: NumbersDoc = { ...doc, kind };
  if (kind !== 'averages') delete out.groups;
  else {
    delete out.marks;
    out.groups ??= [{ from: '', to: '' }, { from: '', to: '' }];
  }
  if (!onMap(kind)) for (const k of ['lat', 'lon', 'name', 'reach', 'stay', 'trail'] as const) delete out[k];
  if (kind !== 'globe') delete out.reach;
  else if (out.marks) out.marks = out.marks.slice(0, 1);
  if (kind !== 'lines' && out.y) out.y = out.y.slice(0, 1);
  if (onMap(kind) && !onMap(doc.kind)) delete out.y;
  return out;
}

/** The document as it is sent: without empty fields and the ones of rows that are not filled in yet. */
export function tidy(doc: NumbersDoc): NumbersDoc {
  const full = (v: unknown) => v !== undefined && v !== '' && !(Array.isArray(v) && !v.length);
  const clean = <T extends object>(o: T): T => Object.fromEntries(Object.entries(o).filter(([, v]) => full(v))) as T;
  const out = clean({ ...doc, marks: doc.marks?.filter((m) => full(m.x)).map(clean) });
  if (doc.groups) out.groups = doc.groups.map(clean);
  delete out.sha256; // the server writes the one of the file it drew
  return out;
}
