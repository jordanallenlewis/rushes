// The home page's model: what state a project is in, and the one next action that fits it.
import type { Status } from './types';
import { runStatusText, type RunRow } from './runs';

export type ProjectKind = 'empty' | 'new' | 'running' | 'review' | 'done' | 'stopped';
export interface ProjectState {
  kind: ProjectKind;
  mark?: MarkKind;
  label: string;
  progress: number | null;
  action: { id: 'add' | 'start' | 'watch' | 'review' | 'open' | 'resume' | 'storyboard'; label: string };
}

export function statusProgress(st: Status | null | undefined): number | null {
  const all = Object.entries(st?.stages ?? {}).filter(([name]) => !st?.unneeded?.[name]).map(([, row]) => row);
  if (!all.length) return null;
  const done = all.filter((s) => s.status === 'done' || s.status === 'skipped').length;
  return Math.min(1, done / all.length);
}

export function projectState(files: number, run: RunRow | undefined, status?: Status | null): ProjectState {
  if (run?.running) {
    const p = statusProgress(status);
    return { kind: 'running', label: p === null ? 'Running' : `Running ${Math.round(p * 100)}%`, progress: p, action: { id: 'watch', label: 'Watch progress' } };
  }
  if (!run || run.status === 'none') {
    if (!files) return { kind: 'empty', label: 'No footage yet', progress: null, action: { id: 'add', label: 'Add footage' } };
    if (run?.storyboard) return { kind: 'new', label: 'Storyboard', progress: null, action: { id: 'storyboard', label: 'Open storyboard' } };
    return { kind: 'new', label: 'Not started', progress: null, action: { id: 'start', label: 'Continue' } };
  }
  if (run.master && (run.status === 'done' || (run.status === 'failed' && run.checks?.failed))) {
    const mark = runMark(run);
    const kind = mark === 'review' || mark === 'stopped' ? mark : 'done';
    return { kind, mark, label: runStatusText(run), progress: null, action: { id: kind === 'done' ? 'open' : 'watch', label: 'Open' } };
  }
  if (run.status === 'waiting') return { kind: 'review', label: 'Waiting for you', progress: null, action: { id: 'watch', label: 'Continue' } };
  if (run.status === 'failed') return { kind: 'stopped', label: 'Stopped', progress: null, action: { id: 'resume', label: 'Resume' } };
  if (run.draft) return { kind: 'review', label: 'Needs review', progress: null, action: { id: 'review', label: 'Review' } };
  return { kind: 'stopped', label: 'Part done', progress: null, action: { id: 'resume', label: 'Resume' } };
}

/** The project list's filters: every project, or the ones in one state. */
export const HOME_FILTERS = [
  { id: 'all', label: 'All' },
  { id: 'running', label: 'Running' },
  { id: 'review', label: 'Needs review' },
  { id: 'done', label: 'Done' },
] as const;
export type HomeFilter = (typeof HOME_FILTERS)[number]['id'];
export const inFilter = (filter: HomeFilter, kind: ProjectKind): boolean => filter === 'all' || filter === kind;

/** From this many projects on, the list is rows unless the person chose the grid. */
export const LIST_FROM = 8;
export type HomeLayout = 'grid' | 'list';
export function homeLayout(saved: string | null | undefined, count: number): HomeLayout {
  if (saved === 'grid' || saved === 'list') return saved;
  return count >= LIST_FROM ? 'list' : 'grid';
}

/** The shape beside a project's state (components/StateMark.svelte). */
export type MarkKind = 'idle' | 'running' | 'review' | 'done' | 'stopped';
export const markOf = (kind: ProjectKind): MarkKind => (kind === 'empty' || kind === 'new' ? 'idle' : kind);
/** The same shape for one run of a project, whose status is the server's word. */
export function runMark(run: { running?: unknown; status?: string; master?: boolean; checks?: RunRow['checks'] } | null | undefined): MarkKind {
  if (run?.running) return 'running';
  if (run?.status === 'done') {
    if (run.master === undefined) return 'done'; // a command status alone
    if (!run.master || run.checks === undefined) return 'idle';
    if (run.checks?.failed) return 'stopped';
    return run.checks?.passed && !run.checks.warned ? 'done' : 'review';
  }
  if (run?.status === 'waiting') return 'review';
  return run?.status === 'failed' || run?.status === 'partial' ? 'stopped' : 'idle';
}

/** How a project's state is written: strong only where it asks for attention. */
export function stateTone(kind: ProjectKind): 'run' | 'ok' | 'warn' | 'ask' | 'idle' {
  if (kind === 'running') return 'run';
  if (kind === 'done') return 'ok';
  if (kind === 'stopped') return 'warn';
  if (kind === 'review') return 'ask';
  return 'idle';
}

export function takeNameProblem(name: string): string {
  if (!name) return 'Give the project a name.';
  if (name.length > 128) return 'Use at most 128 characters.';
  if (!/^[A-Za-z0-9]/.test(name)) return 'Start with a letter or a digit.';
  if (!/^[A-Za-z0-9][A-Za-z0-9._ -]*$/.test(name)) return 'Use letters, digits, spaces, dots, dashes and underscores only.';
  if (/[. ]$/.test(name)) return 'Do not end with a dot or a space.';
  if (/^(con|prn|aux|nul|com[1-9]|lpt[1-9]) *(\.|$)/i.test(name)) return 'That name is reserved on Windows; pick another.';
  if (['profiles', 'example'].includes(name.toLowerCase())) return `"${name}" is reserved; pick another name.`;
  return '';
}

const PROFILE_NAMES: Record<string, string> = {
  'talking-head': 'Talking head',
  'podcast-2cam': 'Podcast',
  'screen-tutorial': 'Screen tutorial',
  shorts: 'Short vertical',
  'short-vertical': 'Short vertical',
  'voiceover-essay': 'Voiceover essay',
  'news-explainer': 'News explainer',
  gameplay: 'Gameplay',
  vlog: 'Vlog',
  // the starter styles (examples/styles)
  'action-and-sport': 'Action and sport',
  'calm-and-slow': 'Calm and slow',
  'fast-upright-short': 'Fast upright short',
  'made-by-hand': 'Made by hand',
  'product-demo': 'Product demo',
  'screen-lesson': 'Screen lesson',
  'talk-to-camera': 'Talk to camera',
  'travel-day': 'Travel day',
  'two-person-interview': 'Two-person interview',
  'voice-over-pictures': 'Voice over pictures',
};

export function profileName(id: string): string {
  return PROFILE_NAMES[id] ?? id.split(/[-_]+/).filter(Boolean).map((word) => word[0]?.toUpperCase() + word.slice(1)).join(' ');
}

export function cleanProfileDescription(description: string): string {
  return description.replace(/\s*\([^)]*(?:v\s*0\.1|stub|on the roadmap)[^)]*\)/gi, '').replace(/\s{2,}/g, ' ').trim();
}

export function compareProfiles(a: string, b: string): number {
  if (a === 'talking-head') return b === 'talking-head' ? 0 : -1;
  if (b === 'talking-head') return 1;
  return profileName(a).localeCompare(profileName(b));
}

/** What you filmed, the most common first; in each group the usual choice first. */
const PROFILE_GROUPS: { name: string; ids: string[] }[] = [
  { name: 'Someone talking', ids: ['talking-head', 'talk-to-camera', 'podcast-2cam', 'two-person-interview', 'news-explainer', 'calm-and-slow'] },
  { name: 'A screen or a product', ids: ['screen-tutorial', 'screen-lesson', 'product-demo'] },
  { name: 'Upright, for phones', ids: ['short-vertical', 'shorts', 'fast-upright-short'] },
  { name: 'A voice over pictures', ids: ['voiceover-essay', 'voice-over-pictures'] },
  { name: 'Out and about, at work or in a game', ids: ['vlog', 'travel-day', 'action-and-sport', 'made-by-hand', 'gameplay'] },
];
export interface ProfileGroup<T> { name: string; items: T[] }

/** The profiles by what they are for. Those a person made or added come first: nobody has them without wanting them. */
export function groupProfiles<T extends { name: string }>(rows: T[]): ProfileGroup<T>[] {
  const listed = new Set(PROFILE_GROUPS.flatMap((g) => g.ids));
  const own = rows.filter((r) => !listed.has(r.name)).sort((a, b) => compareProfiles(a.name, b.name));
  const known = PROFILE_GROUPS.map((g) => ({ name: g.name, items: g.ids.flatMap((id) => rows.filter((r) => r.name === id)) }));
  return [{ name: 'Yours', items: own }, ...known].filter((g) => g.items.length);
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  const u = ['KB', 'MB', 'GB', 'TB']; let v = n / 1024; let i = 0;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${u[i]}`;
}

declare const __RUSHES_REPO_URL__: string;
export const REPO_URL = typeof __RUSHES_REPO_URL__ === 'string' ? __RUSHES_REPO_URL__ : '';
const PACKAGE_URL = 'https://pypi.org/project/rushes/';
const doc = (path: string): string => (REPO_URL ? `${REPO_URL}/blob/main/docs/${path}` : PACKAGE_URL);
export const DOCS_URL = REPO_URL ? `${REPO_URL}/tree/main/docs#readme` : PACKAGE_URL;
export const FIRST_VIDEO_URL = doc('tutorials/first-video.md');
export const WORKERS_DOCS_URL = doc('remote-workers.md');
export const PAIRING_DOCS_URL = doc('how-to/two-computers.md');
export const AGENTS_DOCS_URL = doc('agents.md');
export const FILES_URL = doc('reference/shared-styles.md');
