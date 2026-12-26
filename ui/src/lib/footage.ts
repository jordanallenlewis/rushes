// Free footage for a part of the storyboard (#1100): what the server says, and how the page puts it into words.
import { fmtBytes } from './home';
import { clock } from './storyboard';

export type FootageKind = 'video' | 'photo';
export interface Terms { id: string; label: string; url: string; credit: boolean; note: string }
export interface FoundItem {
  id: string; kind: FootageKind; title: string; page: string; maker: string; terms: Terms; library: string;
  seconds: number | null; width: number | null; height: number | null; bytes: number | null;
  /** Somebody in it can be recognised. */
  people: boolean; picture: boolean; preview: boolean;
  /** Its file, when it is in the project already. */
  file: string | null;
}
export interface FoundList { words: string; kind: FootageKind; asked: string[]; results: FoundItem[]; left_out: Record<string, number>; problems: string[] }
export interface Stretch { from: number; seconds: number; why: string }
export interface Brought { id: string; file: string; kind: 'clip' | 'still'; seconds: number | null; stretches: Stretch[]; source: { title: string; credit: string } }
export interface Coming { id: string; part: string; state: 'coming' | 'stopping' | 'done' | 'failed' | 'stopped'; got: number; total: number; error: string; file: Brought | null }
export interface FootagePanel { private: boolean; asked: { id: string; name: string; site: string; kinds: FootageKind[] }[]; words: string; seconds: number | null; coming: Coming | null }

/** Whether a file is still on its way, or being taken away again. */
export const underWay = (c: Coming | null): boolean => c?.state === 'coming' || c?.state === 'stopping';

export const listed = (names: string[]): string => (names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`);

/** "0:29, 1280 x 720, 40 MB": what is known of it. */
export function factsOf(f: FoundItem): string {
  return [f.seconds ? clock(f.seconds) : '', f.width && f.height ? `${f.width} x ${f.height}` : '', f.bytes ? fmtBytes(f.bytes) : ''].filter(Boolean).join(', ');
}
/** What was found but is not shown, and why; '' when there is none. */
export function leftOut(l: FoundList): string {
  const rows = Object.entries(l.left_out);
  const n = rows.reduce((s, [, k]) => s + k, 0);
  return n ? `${n} more ${n === 1 ? 'is' : 'are'} not shown: ${rows.map(([why]) => why).join('; ')}.` : '';
}
/** How long the picture shows: to the end of the part, or as long as the clip still runs. */
export const holdOf = (part: number, from: number, clip: number | null): number => Math.round(Math.max(0.5, Math.min(part, clip === null ? part : clip - from)) * 1000) / 1000;
/** The change of the storyboard that shows it on the part. */
export function seenOf(f: Brought, from: number, part: number): Record<string, unknown> {
  return { kind: f.kind, file: f.file, from: f.kind === 'clip' ? from : 0, hold: holdOf(part, from, f.kind === 'clip' ? f.seconds : null), shows: f.source.title };
}
