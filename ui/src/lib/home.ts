// The home page's model: what state a project is in, and the one next action that fits it.
import type { Status } from './types';
import { isWorking, runStatusText, type RunRow } from './runs';

export type ProjectKind = 'empty' | 'new' | 'running' | 'review' | 'waiting' | 'checks' | 'done' | 'stopped';
export interface ProjectState {
  kind: ProjectKind;
  label: string;
  progress: number | null;
  action: { id: 'add' | 'start' | 'watch' | 'review' | 'open' | 'resume' | 'storyboard' | 'checks'; label: string };
}

export function statusProgress(st: Status | null | undefined): number | null {
  const all = Object.entries(st?.stages ?? {}).filter(([name]) => !st?.unneeded?.[name]).map(([, row]) => row);
  if (!all.length) return null;
  const done = all.filter((s) => s.status === 'done' || s.status === 'skipped').length;
  return Math.min(1, done / all.length);
}

export function projectState(files: number, run: RunRow | undefined, status?: Status | null): ProjectState {
  if (isWorking(run)) {
    const p = statusProgress(status);
    return { kind: 'running', label: p === null ? 'Running' : `Running ${Math.round(p * 100)}%`, progress: p, action: { id: 'watch', label: 'Watch progress' } };
  }
  if (!run || run.status === 'none') {
    if (!files) return { kind: 'empty', label: 'No footage', progress: null, action: { id: 'add', label: 'Add footage' } };
    if (run?.storyboard) return { kind: 'new', label: 'Storyboard', progress: null, action: { id: 'storyboard', label: 'Open storyboard' } };
    return { kind: 'new', label: 'Not started', progress: null, action: { id: 'start', label: 'Start' } };
  }
  if (run.status === 'waiting') return { kind: 'waiting', label: runStatusText(run), progress: null, action: run.waits_for === 'signoff' ? { id: 'review', label: 'Review' } : { id: 'storyboard', label: run.storyboard === false ? 'Make storyboard' : 'Open storyboard' } };
  if (run.ready) return { kind: 'waiting', label: runStatusText(run), progress: null, action: { id: 'resume', label: 'Make the video' } };
  if (run.status === 'done' && run.master) return { kind: 'done', label: 'Done', progress: null, action: { id: 'open', label: 'Open' } };
  // the video is there: running it again is not what comes next, seeing what the check found is
  if (run.status === 'failed' && run.checks_failed && run.master) return { kind: 'checks', label: runStatusText(run), progress: null, action: { id: 'checks', label: 'See the checks' } };
  if (run.status === 'failed') return { kind: 'stopped', label: runStatusText(run), progress: null, action: { id: 'resume', label: 'Resume' } };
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
export const inFilter = (filter: HomeFilter, kind: ProjectKind): boolean => filter === 'all' || filter === kind || (filter === 'review' && (kind === 'waiting' || kind === 'checks'));

/** From this many projects on, the list is rows unless the person chose the grid. */
export const LIST_FROM = 8;
export type HomeLayout = 'grid' | 'list';
export function homeLayout(saved: string | null | undefined, count: number): HomeLayout {
  if (saved === 'grid' || saved === 'list') return saved;
  return count >= LIST_FROM ? 'list' : 'grid';
}

/** The dot beside a project's state: a colour only where the state asks for attention. */
export function stateTone(kind: ProjectKind): 'run' | 'ok' | 'warn' | 'ask' | 'idle' {
  if (kind === 'running') return 'run';
  if (kind === 'done') return 'ok';
  if (kind === 'stopped' || kind === 'checks') return 'warn';
  if (kind === 'review' || kind === 'waiting') return 'ask';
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

export function suggestTakeName(now = new Date()): string {
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `video-${year}-${month}-${day}`;
}

const PROFILE_NAMES: Record<string, string> = {
  'talking-head': 'Talking head',
  'podcast-2cam': 'Two-camera podcast',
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
/** Where a fault is reported: a build without an address of its own reports to the project itself. */
export const ISSUES_URL = `${REPO_URL || 'https://github.com/jordanallenlewis/rushes'}/issues/new/choose`;
export const SIGNOFF_DOCS_URL = doc('how-to/sign-off.md');
export const FIRST_VIDEO_URL = doc('tutorials/first-video.md');
export const WORKERS_DOCS_URL = doc('remote-workers.md');
export const PAIRING_DOCS_URL = doc('how-to/two-computers.md');
export const AGENTS_DOCS_URL = doc('agents.md');
export const FILES_URL = doc('reference/shared-styles.md');
