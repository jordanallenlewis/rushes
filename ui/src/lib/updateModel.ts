// What is known about versions, and what the studio says about it. Pure; lib/updates.svelte.ts keeps the state.
import { REPO_URL } from './home';
import { ofBytes } from './noticeModel';

export interface CatalogueItem {
  id: string; name: string; kind: 'plugin' | 'model' | 'tool';
  installed: string | null; version: string | null; previous: string | null;
  notes: string; reason: string; download_bytes: number;
  update: boolean; later: boolean; pinned: boolean;
}
export interface Catalogue {
  owner: boolean;
  /** Binds an installation to the signed offers and local versions the owner saw. */
  revision: string;
  /** Unix seconds. A failed attempt delays the next check without replacing the verified list. */
  checked: number | null; attempted: number | null; why: string | null;
  items: CatalogueItem[];
}
export type UpdatePreference = 'keep' | 'later' | 'resume';
export const offered = (item: CatalogueItem) => item.update && !item.pinned && !item.later;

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
}

/** What the desktop app tells the page (rushes_desktop_core::updates::Told). */
export interface Told {
  phase: 'idle' | 'checking' | 'newest' | 'available' | 'downloading' | 'ready' | 'waiting' | 'soon' | 'installing' | 'failed' | 'cannot';
  version: string; next: string | null; summary: string | null; done: number; total: number;
  /** The person asked for what is going on. */
  asked: boolean;
  automatic?: boolean;
  during: 'check' | 'download' | 'install' | null; why: string | null; seconds: number; checked: number | null; auto: boolean; later: boolean;
  /** Nightlies are offered too. An app from before the switch does not say. */
  nightly?: boolean;
}
/** GET /api/going: everything that a restart would end now. The app asks the same before it installs. */
export interface Going { busy: boolean; closed: boolean; work: { kind: string; count: number }[] }
export const WORK: Record<string, { it: string; when: string }> = {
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

export type ShellAsk = 'hello' | 'check' | 'install' | 'stop' | 'later' | 'auto-on' | 'auto-off' | 'nightly-on' | 'nightly-off';

/** The Python way to write a version: the app says 0.4.0-beta.2 where the engine says 0.4.0b2, and 0.4.8-0.1 for 0.4.7.1. */
export const plainVersion = (v: string): string => nightOf(v) ?? v.replace(/^v/, '').replace(/\.(\d+)-0\.(\d+)$/, (_, z: string, n: string) => `.${+z - 1}.${n}`).replace(/-?(alpha|beta|rc)\.?(\d+)$/, (_, s: string, n: string) => (s === 'rc' ? 'rc' : s[0]) + n);
/** 0.5.0-0.dev.20270102 is 0.5.0.dev20270102, and 0.5.0-rc.1.dev.20270102 is 0.5.0rc2.dev20270102 (scripts/app_version.py). */
function nightOf(v: string): string | null {
  const m = /^v?(\d+\.\d+\.\d+)-(?:0|(alpha|beta|rc)\.(\d+))\.dev\.(\d+)$/.exec(v);
  return m && m[1] + (m[2] ? (m[2] === 'rc' ? 'rc' : m[2][0]) + (+m[3] + 1) : '') + '.dev' + m[4];
}
export const isNightly = (v: string): boolean => /\.dev\.?\d/.test(v);
export const notesOf = (v: string): string => `${REPO_URL}/releases/tag/${isNightly(v) ? 'nightly' : 'v' + plainVersion(v)}`;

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
  if (i.oldPage) return { title: 'Reload to finish the update', text: 'This page is from before it.', tone: 'news', act: { id: 'reload', label: 'Reload', main: true } };
  if (told && told.phase !== 'cannot') return byApp(told, i);
  if (!v.here) return { title: `Rushes ${v.version}`, text: 'Rushes is updated on the device it runs on.', tone: 'plain' };
  if (v.method === 'menu') return { title: 'The Rushes app updates itself', text: 'Check for updates in its own window.', tone: 'plain' };
  const act = { id: 'check' as const, label: 'Check for updates' };
  if (i.checking) return { title: 'Checking…', text: '', tone: 'plain', progress: { done: 0, total: 0, text: 'Looking for the newest release on GitHub.' } };
  if (v.why) return { title: 'Could not check', text: v.why, tone: 'bad', act: { ...act, label: 'Try again' } };
  if (v.newer && v.newest) return { title: `Rushes ${v.newest} is out`, text: [v.summary, v.how].filter(Boolean).join(' '), tone: 'news', act: { ...act, label: 'Check again' }, command: v.command || undefined, link: { label: v.command ? "What's new" : 'Open the release page', href: v.url } };
  if (!v.checked) return { title: 'Not checked yet', text: 'Rushes asks GitHub for the newest release when you press the button.', tone: 'plain', act };
  return { title: 'You have the newest version', text: looked(v.checked, i.ago), tone: 'ok', act };
}

function byApp(t: Told, i: { work: readonly string[]; ago: (t: number) => string }): Standing {
  const next = t.next ? plainVersion(t.next) : '';
  const link = next ? { label: "What's new", href: notesOf(next) } : undefined;
  const check = { id: 'check' as const, label: 'Check for updates' };
  const back = leaves(t);
  const install = { id: 'install' as const, label: i.work.length ? `Update when ${workWords(i.work).when}` : back ? 'Go back and restart' : 'Update and restart', main: true };
  switch (t.phase) {
    case 'checking': return { title: 'Checking for updates', text: '', tone: 'plain', progress: { done: 0, total: 0, text: 'Looking for the newest release on GitHub.' } };
    case 'newest': if (next && !t.why) return { title: `Rushes ${next} is out`, text: 'Some computers get it first. Check for updates to get it now.', tone: 'plain', act: check, link };
      return { title: 'You have the newest version', text: t.why ?? looked(t.checked, i.ago), tone: 'ok', act: check };
    case 'available': return { title: back ? `Go back to Rushes ${next}` : `Rushes ${next} is available`, text: back ? LEAVE : t.summary ?? 'It downloads, then Rushes restarts.', tone: 'news', act: install, link };
    case 'downloading': return { title: `Downloading Rushes ${next}`, text: '', tone: 'plain', progress: { done: t.done, total: t.total, text: [ofBytes(t.done, t.total), 'You can keep editing.'].filter(Boolean).join(' · ') }, link };
    case 'ready': return { title: `Rushes ${next} is ready`, text: t.summary ?? 'It is downloaded and starts after a restart.', tone: 'news', act: install, link };
    case 'waiting': return { title: `The update waits for ${workWords(i.work).it}`, text: 'Then Rushes restarts.', tone: 'news', act: { id: 'stop', label: 'Do not wait' }, link };
    case 'soon': return { title: 'Everything has finished', text: `Rushes restarts in ${t.seconds} s.`, tone: 'news', act: { id: 'stop', label: 'Not now' }, link };
    case 'installing': return { title: `Installing Rushes ${next}`, text: '', tone: 'plain', progress: { done: 0, total: 0, text: 'Rushes will restart in a moment.' } };
    case 'failed': return { ...failure(t), tone: 'bad', act: t.during === 'check' ? { ...check, label: 'Try again' } : { ...install, label: 'Try again' }, link: t.during === 'check' ? undefined : { label: 'Release page', href: `${REPO_URL}/releases/latest` } };
    default: return { title: t.checked ? 'No newer version was found' : 'Not checked yet', text: looked(t.checked, i.ago), tone: 'plain', act: check };
  }
}

/** The switch is off, and a nightly still runs: what is offered is the newest release, older or not. */
export const leaves = (t: Told): boolean => t.nightly === false && isNightly(t.version) && !!t.next;
export const LEAVE = 'This is the newest release. You are running a nightly. Your projects and settings stay.';

/** What went wrong and that nothing is lost. */
export function failure(t: Pick<Told, 'during' | 'why' | 'next'>): { title: string; text: string } {
  const why = t.why ?? 'The app did not say why.';
  if (t.during === 'check') return { title: 'Could not check for updates', text: why };
  const what = t.during === 'download' ? 'The update was not downloaded' : 'The update was not installed';
  return { title: what, text: `${why} Rushes works as before.` };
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
