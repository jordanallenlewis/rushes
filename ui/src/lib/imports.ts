// Footage the server copies from somewhere a person keeps files (capabilities.imports, GET api/imports).

/** The places this page has a name for. One the server names and this list doesn't is left out. */
export const IMPORT_PLACES = { google: 'Google Drive', dropbox: 'Dropbox' } as const;
export type ImportPlace = keyof typeof IMPORT_PLACES;

export interface ImportFile {
  id: string;
  source: ImportPlace;
  /** null until the server has looked at the file. */
  name: string | null;
  state: 'waiting' | 'moving' | 'done' | 'failed';
  /** null until the server has looked at the file. */
  bytes: number | null;
  moved: number;
  /** The connection dropped and the server is trying again. */
  retrying?: boolean;
  /** Why it failed, and what to do, in the server's words. */
  message?: string | null;
}
/** `sources`: the places that are switched on, by their key in IMPORT_PLACES. `files`: newest first. `here`: what can go into the project at once. */
export interface Imports { sources: string[]; files: ImportFile[]; here?: HereFile[]; }
/** A recording that is with the server already and in no project. `until`: when it is deleted, in seconds, if ever. */
export interface HereFile { id: string; name: string; bytes: number; until?: number | null; }

export function hereSays(f: HereFile, size: (n: number) => string): string {
  if (!f.until) return size(f.bytes);
  const at = new Date(f.until * 1000);
  return `${size(f.bytes)}. Deleted on ${at.toLocaleDateString(undefined, { day: 'numeric', month: 'long' })} at ${at.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })} unless you edit it before then.`;
}

export const copying = (f: ImportFile): boolean => f.state === 'waiting' || f.state === 'moving';

export function copySays(f: ImportFile, size: (n: number) => string): string {
  const place = IMPORT_PLACES[f.source] ?? 'there';
  if (f.state === 'waiting') return `Waiting to be copied from ${place}`;
  if (f.retrying) return `The connection to ${place} dropped. Trying again.`;
  if (f.bytes == null) return `Looking at the file in ${place}`;
  return `${size(f.moved)} of ${size(f.bytes)} copied from ${place}`;
}
