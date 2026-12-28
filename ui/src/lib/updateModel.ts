// What is known about versions, and what the studio says about it. Pure; lib/updates.svelte.ts keeps the state.
import { REPO_URL } from './home';
import { ofBytes } from './noticeModel';
import { stepName } from './stepNames';

/** GET /api/updates: the engine that runs, and what it last heard about newer ones. */
export interface VersionState {
  version: string; build: string; system: string;
  /** Who updates this installation: `menu` is the desktop app itself, the others are done by hand (`how`, `command`). */
  method: string; how: string; command: string;
  auto: boolean; checked: number | null; newest: string | null; newer: boolean; summary: string; url: string; notes: string;
  why: string | null;
  /** The script of the studio this engine serves now. */
  page: string | null;
  /** This page runs on the device Rushes runs on. */
  here: boolean;
  edits?: PendingEdit[];
}

/** What the desktop app tells the page (rushes_desktop_core::updates::Told). */
export interface Told {
  phase: 'idle' | 'checking' | 'newest' | 'available' | 'downloading' | 'ready' | 'waiting' | 'soon' | 'installing' | 'failed' | 'cannot';
  version: string; next: string | null; summary: string | null; done: number; total: number;
  /** The person asked for what is going on. */
  asked: boolean;
  during: 'check' | 'download' | 'install' | null; why: string | null; seconds: number; checked: number | null; auto: boolean; later: boolean;
}
interface PendingEdit { take: string; /** what the studio calls the project */ name?: string; profile: string; reason: 'running' | 'storyboard' | 'signoff'; steps: string[] }
/** GET /api/going?update=1: everything an update waits for, including review stops. */
export interface Going { busy: boolean; closed: boolean; work: { kind: string; count: number }[]; edits?: PendingEdit[] }

export function editWarning(edits: PendingEdit[] = [], installed = false): string {
  return edits.map(({ take, name, profile, reason, steps }) => {
    const state = reason === 'running' ? 'is running' : reason === 'storyboard' ? 'waits for storyboard approval' : 'waits for sign-off';
    const when = installed ? 'Rushes keeps compatible results but may need to repeat' : 'Updating now could make Rushes repeat';
    const risk = steps.length ? ` ${when} ${steps.map(stepName).join(', ')}.` : '';
    return `${name || take} (${profile}) ${state}.${risk}`;
  }).join(' ');
}

export function installLabel(work: readonly string[], edits?: PendingEdit[]): string {
  if (edits?.length) return edits.length === 1 ? 'Update after this edit' : 'Update after these edits';
  return work.length ? `Update when ${workWords(work).when}` : 'Update and restart';
}
const WORK: Record<string, { it: string; when: string }> = {
  edit: { it: 'your edit', when: 'this edit finishes' },
  storyboard: { it: 'the storyboard', when: 'the storyboard is made' },
  upload: { it: 'the files you are adding', when: 'the files are here' },
  feedback: { it: 'your feedback', when: 'your feedback is applied' },
  download: { it: 'the download', when: 'the download finishes' },
  device: { it: 'the device that uses this one', when: 'the other device is done' },
};
/** What the update waits for, in words. More than one thing, or one without a name of its own, is "what is going on". */
export function workWords(kinds: readonly string[]): { it: string; when: string } {
  return (kinds.length === 1 && WORK[kinds[0]]) || { it: 'what is going on', when: 'this finishes' };
}

export type ShellAsk = 'hello' | 'check' | 'install' | 'stop' | 'later' | 'auto-on' | 'auto-off';

/** The Python way to write a version: the app says 0.4.0-beta.2 where the engine says 0.4.0b2. */
export const plainVersion = (v: string): string => v.replace(/^v/, '').replace(/-?(alpha|beta|rc)\.?(\d+)$/, (_, s: string, n: string) => (s === 'rc' ? 'rc' : s[0]) + n);
export const notesOf = (v: string): string => `${REPO_URL}/releases/tag/v${plainVersion(v)}`;

const looked = (t: number | null, ago: (t: number) => string) => (t ? `Checked ${ago(t)}.` : '');

export type UpdateAct = 'check' | 'install' | 'stop' | 'reload';
export interface Standing {
  /** The state in a few words, and more about it. */
  title: string; text: string;
  tone: 'plain' | 'ok' | 'news' | 'bad';
  act?: { id: UpdateAct; label: string; main?: boolean };
  /** A command to copy, for an installation that is updated by hand. */
  command?: string; link?: { label: string; href: string };
  progress?: { done: number; total: number; text: string } | null;
}

/** The first row of Settings, Updates. `ago` words a time, `work`: the kinds of work that go on here. */
export function standing(v: VersionState | null, told: Told | null, i: { checking: boolean; oldPage: boolean; work: readonly string[]; ago: (t: number) => string }): Standing {
  if (!v) return { title: 'Looking at this version…', text: '', tone: 'plain' };
  const warning = editWarning(v.edits, i.oldPage);
  if (i.oldPage) return { title: 'Reload to finish the update', text: warning || 'This page is from before it.', tone: 'news', act: { id: 'reload', label: 'Reload', main: true } };
  if (told && told.phase !== 'cannot') return byApp(told, i, v.edits);
  if (!v.here) return { title: `Rushes ${v.version}`, text: 'Rushes is updated on the device it runs on.', tone: 'plain' };
  if (v.method === 'menu') return { title: 'The Rushes app updates itself', text: 'Check for updates in its own window.', tone: 'plain' };
  const act = { id: 'check' as const, label: 'Check for updates' };
  if (i.checking) return { title: 'Checking…', text: 'Asking GitHub for the newest release.', tone: 'plain', act: { ...act, label: 'Checking…' } };
  if (v.why) return { title: 'Could not check', text: v.why, tone: 'bad', act: { ...act, label: 'Try again' } };
  if (v.newer && warning) return { title: installLabel(i.work, v.edits), text: warning, tone: 'news', act: { ...act, label: 'Check again' } };
  if (v.newer && v.newest) return { title: `Rushes ${v.newest} is out`, text: [v.summary, v.how].filter(Boolean).join(' '), tone: 'news', act: { ...act, label: 'Check again' }, command: v.command || undefined, link: { label: v.command ? "What's new" : 'Open the release page', href: v.url } };
  if (!v.checked) return { title: 'Not checked yet', text: 'Rushes asks GitHub for the newest release when you press the button.', tone: 'plain', act };
  return { title: 'You have the newest version', text: looked(v.checked, i.ago), tone: 'ok', act };
}

function byApp(t: Told, i: { work: readonly string[]; ago: (t: number) => string }, edits?: PendingEdit[]): Standing {
  const next = t.next ? plainVersion(t.next) : '';
  const link = next ? { label: "What's new", href: notesOf(next) } : undefined;
  const check = { id: 'check' as const, label: 'Check for updates' };
  const install = { id: 'install' as const, label: installLabel(i.work, edits), main: true };
  const warning = editWarning(edits);
  switch (t.phase) {
    case 'checking': return { title: 'Checking…', text: 'Asking GitHub for the newest release.', tone: 'plain', act: { ...check, label: 'Checking…' } };
    case 'newest': return { title: 'You have the newest version', text: t.why ?? looked(t.checked, i.ago), tone: 'ok', act: check };
    case 'available': return { title: `Rushes ${next} is available`, text: warning || (t.summary ?? 'It downloads, then Rushes restarts.'), tone: 'news', act: install, link };
    case 'downloading': return { title: `Downloading Rushes ${next}`, text: 'You can go on working.', tone: 'plain', progress: { done: t.done, total: t.total, text: ofBytes(t.done, t.total) }, link };
    case 'ready': return { title: `Rushes ${next} is ready`, text: warning || (t.summary ?? 'It is downloaded and starts after a restart.'), tone: 'news', act: install, link };
    case 'waiting': return { title: `The update waits for ${workWords(i.work).it}`, text: warning || 'Then Rushes restarts.', tone: 'news', act: { id: 'stop', label: 'Do not wait' }, link };
    case 'soon': return { title: 'Everything has finished', text: `Rushes restarts in ${t.seconds} s.`, tone: 'news', act: { id: 'stop', label: 'Not now' }, link };
    case 'installing': return { title: `Installing Rushes ${next}`, text: 'It restarts in a moment.', tone: 'plain', progress: { done: 0, total: 0, text: '' } };
    case 'failed': return {
      ...failure(t, warning), tone: 'bad',
      act: t.during === 'check' ? { ...check, label: 'Try again' } : warning ? install : { ...install, label: 'Try again' },
      link: t.during === 'check' || warning ? undefined : { label: 'Release page', href: `${REPO_URL}/releases/latest` },
    };
    default: return { title: t.checked ? 'No newer version was found' : 'Not checked yet', text: looked(t.checked, i.ago), tone: 'plain', act: check };
  }
}

/** What went wrong and that nothing is lost. */
export function failure(t: Pick<Told, 'during' | 'why' | 'next'>, warning = ''): { title: string; text: string } {
  const why = t.why ?? 'The app did not say why.';
  if (t.during === 'check') return { title: 'Could not check for updates', text: why };
  const what = t.during === 'download' ? 'The update was not downloaded' : 'The update was not installed';
  return { title: what, text: `${why} ${warning || 'Rushes works as before.'}` };
}

/** The version in the sidebar: always there, and calm when something waits. */
export function versionLine(v: VersionState, told: Told | null, oldPage: boolean): { label: string; short: string; news: string } {
  const app = told && told.phase !== 'cannot' ? told : null;
  const news = oldPage ? 'Reload to finish'
    : app ? (app.phase === 'ready' ? 'Update ready' : app.phase === 'available' ? 'Update available' : app.phase === 'waiting' || app.phase === 'soon' ? 'Update waits' : app.phase === 'installing' ? 'Updating' : '')
      : v.newer && v.here ? 'Update available' : '';
  return { label: `Rushes ${v.version}`, short: v.version, news };
}

/** What "Copy" puts on the clipboard for a bug report: versions and the system, nothing about the person. */
export function aboutText(v: VersionState, told: Told | null): string {
  return aboutRows(v, told).map((r) => `${r.name}: ${r.value}`).join('\n');
}
export function aboutRows(v: VersionState, told: Told | null): { name: string; value: string }[] {
  const app = told?.version ? plainVersion(told.version) : '';
  return [
    { name: 'Rushes', value: v.version },
    ...(app && app !== v.version ? [{ name: 'Desktop app', value: app }] : []),
    ...(v.build ? [{ name: 'Build', value: v.build }] : []),
    { name: 'System', value: v.system },
  ];
}

/** The script this page runs, when it is a built studio. */
export function pageScript(doc: Document = document): string | null {
  const src = doc.querySelector<HTMLScriptElement>('script[type="module"][src*="/assets/"]')?.getAttribute('src');
  return src?.split('/').at(-1)?.split('?')[0] ?? null;
}
