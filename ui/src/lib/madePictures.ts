// Clips and pictures Rushes makes for a part of the storyboard (#1099): what the server says of them
// (src/rushes/serve/pictures.py) and what the page says in words. Nothing here fetches or stores anything.
import { addPicture, fileName, laidOver, seconds, swapPicture, type Beat, type Part, type PictureFile, type Said, type Seen } from './storyboard';

export type MadeKind = 'clip' | 'still' | 'drawing';
/** `jumps` is false where not even the rules looked: it was stopped, or that part of the check failed. */
export interface Looked { model: string; letters: boolean; jumps?: boolean; why: string }
export interface Doubt { kind: string; say: string }
export interface MadePicture {
  file: string; kind: MadeKind; part: string; job: string; request: string; look: string; like: string | null; /** null: the service takes none. */ seed: number | null;
  name: string; model: string | null; computer: string; place: Place; at: string; by: string; seconds: number;
  width: number; height: number; /** Its light copy. */ key: string;
  doubts: Doubt[]; /** The model that looked at it, or why none did. */ looked: Looked;
}
export type Place = 'here' | 'paired' | 'network' | 'online';
export interface Cost { kind: 'free' | 'priced' | 'unknown' | 'plan'; each?: number; currency?: string }
export interface Service {
  id: string; name: string; model: string; place: Place; computer: string; local: boolean; ready: boolean; why: string;
  /** Seconds one version takes, measured here before; null: never yet. */
  each_s: number | null; most_s: number; cost: Cost; /** Whether it takes a picture as the style. */ style: boolean;
}
export interface MadeJob {
  id: string; part: string; title: string; kind: MadeKind; request: string; versions: number; name: string; place: Place; computer: string;
  each_s: number | null; state: 'waiting' | 'running' | 'done' | 'failed' | 'stopped'; now: number; share: number | null; made: string[];
  problems: string[]; error: string; started: number;
}
export interface MadePlan {
  part: string; request: string; seconds: number; like: string | null; versions: number;
  kinds: Record<MadeKind, { look: string; services: Service[] }>;
}
export interface MadeAnswer { pictures: MadePicture[]; jobs: MadeJob[]; plan?: MadePlan }
export interface MakeRequest { do: 'make'; part: string; kind: MadeKind; request: string; like?: string; versions: number; service: string }

export const KINDS: [MadeKind, string][] = [['clip', 'Clip'], ['still', 'Photo'], ['drawing', 'Drawing']];
const MANY: Record<MadeKind, string> = { clip: 'clips', still: 'photos', drawing: 'drawings' };
export const going = (j: MadeJob): boolean => j.state === 'waiting' || j.state === 'running';

/** "about 2 min", "about 40 s". */
export function about(s: number): string {
  if (s < 90) return `about ${Math.max(5, Math.round(s / 5) * 5)} s`;
  return s < 5400 ? `about ${Math.round(s / 60)} min` : `about ${(s / 3600).toFixed(1).replace(/\.0$/, '')} h`;
}
export const placeOf = (s: { place: Place; computer: string }): string => (s.place === 'online' ? 'on the internet' : `on ${s.computer || 'this computer'}`);
export function costText(cost: Cost, versions: number): string {
  if (cost.kind === 'priced') {
    if (cost.each == null) return 'The service has no price listed';
    const total = cost.each * versions;
    const amount = total > 0 && total < 0.01 ? Number(total.toPrecision(12)) : total.toFixed(2);
    return `Costs ${amount} ${cost.currency ?? ''}`.trim();
  }
  return { free: 'Free', plan: 'Counts towards your plan there', unknown: 'May cost money. Your style does not say how much' }[cost.kind];
}
export function timeText(s: Service, versions: number): string {
  if (s.each_s !== null) return `${about(s.each_s * versions).replace('about', 'About')} for ${versions}`;
  return `Not timed yet, at most ${Math.ceil(s.most_s / 60)} min each`;
}
export const makeText = (kind: MadeKind, versions: number): string => `Make ${versions} ${MANY[kind]}`;

/** Where the work is: "Making 2 of 3, 40%, about 1 min left". */
export function jobText(j: MadeJob): string {
  if (j.state === 'waiting') return j.name ? 'Waiting for its turn' : 'Starting';
  const parts = [`Making ${j.now} of ${j.versions}`];
  if (j.share !== null) parts.push(`${Math.round(j.share * 100)}%`);
  if (j.each_s !== null) parts.push(`${about(j.each_s * (j.versions - j.now + 1 - (j.share ?? 0)))} left`);
  return parts.join(', ');
}
/** 0 to 1 over all versions. */
export const jobShare = (j: MadeJob): number => Math.min(1, Math.max(0, (Math.max(0, j.now - 1) + (j.share ?? 0)) / Math.max(1, j.versions)));

export interface Group { job: string; request: string; kind: MadeKind; like: string | null; rows: MadePicture[] }
/** The versions of one part, those of one request together, the newest request first. */
export function groupsOf(rows: MadePicture[], part: string): Group[] {
  const out = new Map<string, Group>();
  for (const r of rows) {
    if (r.part !== part) continue;
    const g = out.get(r.job) ?? { job: r.job, request: r.request, kind: r.kind, like: r.like, rows: [] };
    g.rows.push(r);
    out.set(r.job, g);
  }
  return [...out.values()].reverse();
}

/** The pictures of a part with this version in it: in place of another version made for this part, else where there is
 *  room, else in place of the last one. `instead`: what it takes the place of. */
export function useVersion(b: Beat, p: Part, said: Said | undefined, v: MadePicture, all: MadePicture[]): { rows: Seen[]; instead: string | null } | null {
  const f: PictureFile = { file: v.file, kind: v.kind === 'clip' ? 'clip' : 'still', seconds: v.seconds, of: 'made here' };
  const laid = laidOver(b, p), mine = new Set(all.filter((r) => r.part === v.part).map((r) => r.file));
  if (laid.some((x) => x.seen.file === v.file)) return null;
  const named = (rows: Seen[]) => rows.map((s) => (s.file === v.file ? { ...s, shows: v.request.slice(0, 120), why: 'Made for this part' } : s));
  let k = laid.findIndex((x) => mine.has(x.seen.file ?? ''));
  if (k < 0) {
    const more = addPicture(b, p, said, f);
    if (more) return { rows: named(more), instead: null };
    k = laid.length - 1;
  }
  if (k < 0) return null;
  const rows = swapPicture(b, p, k, f);
  return rows && { rows: named(rows), instead: laid[k].seen.shows ?? fileName(laid[k].seen.file ?? '') };
}
/** What was looked for in a version no model saw. */
export function checkedText(l: Looked): string {
  const what = [l.letters && 'writing', l.jumps !== false && 'jumps'].filter(Boolean).join(' and ');
  return `${what ? `Checked for ${what} only.` : 'Not checked.'} ${l.why}`;
}
/** What stands under a version: how long a clip is. */
export const sizeText = (v: MadePicture): string => (v.kind === 'clip' ? seconds(v.seconds) : v.kind === 'still' ? 'Photo' : 'Drawing');
