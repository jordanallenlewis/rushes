import { render } from '@testing-library/svelte';
import { tick } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import UpdateSettings from '../../src/components/UpdateSettings.svelte';
import { ApiError } from '../../src/lib/api';
import { app } from '../../src/lib/app.svelte';
import { notices } from '../../src/lib/notices.svelte';
import { shell } from '../../src/lib/shell.svelte';
import { aboutText, plainVersion, standing, versionLine, type Told, type VersionState } from '../../src/lib/updateModel';
import { Updates, updates } from '../../src/lib/updates.svelte';
import type { Run } from '../../src/lib/types';

const here: VersionState = { version: '0.4.0b2', build: 'abc1234', system: 'Example OS', method: 'pip', how: 'Close Rushes.', command: 'pip install -U rushes', auto: false, checked: null, newest: null, newer: false, summary: '', url: 'u', notes: 'n', why: null, page: null, here: true };
const told: Told = { phase: 'ready', version: '0.4.0-beta.2', next: '0.5.0', summary: null, done: 0, total: 0, asked: false, during: null, why: null, seconds: 0, checked: 1, auto: true, later: false };
const w = window as unknown as { __RUSHES_UPDATES__?: string };
const card = () => notices.list.find((n) => n.key === 'update');

describe('words', () => {
  const i = { checking: false, oldPage: false, work: [], ago: () => '5 min ago' };
  it('one spelling of a version', () => {
    expect(['0.4.0-beta.2', 'v0.4.0', '0.4.0-rc.1', '0.4.0b2', '0.5.0-0.dev.20270102', '0.5.0-rc.1.dev.20270102', '0.4.8-0.1'].map(plainVersion)).toEqual(['0.4.0b2', '0.4.0', '0.4.0rc1', '0.4.0b2', '0.5.0.dev20270102', '0.5.0rc2.dev20270102', '0.4.7.1']);
  });
  it('every state without the app', () => {
    const t = (v: Partial<VersionState>, x = {}) => standing({ ...here, ...v }, null, { ...i, ...x }).title;
    expect(t({})).toBe('Not checked yet');
    expect(t({}, { checking: true })).toBe('Checking…');
    expect(t({ checked: 9, newest: '0.4.0b2' })).toBe('You have the newest version');
    expect(t({ why: 'GitHub could not be reached.' })).toBe('Could not check');
    expect(t({ newer: true, newest: '0.5.0' })).toBe('Rushes 0.5.0 is out');
    expect(t({ here: false })).toBe('Rushes 0.4.0b2');
    expect(t({ method: 'menu' })).toBe('The Rushes app updates itself');
    expect(t({}, { oldPage: true })).toBe('Reload to finish the update');
  });
  it('an edit that is going changes the main choice', () => {
    expect(standing(here, told, i).act?.label).toBe('Update and restart');
    expect(standing(here, told, { ...i, work: ['edit'] }).act?.label).toBe('Update when this edit finishes');
    expect(standing(here, told, { ...i, work: ['storyboard'] }).act?.label).toBe('Update when the storyboard is made');
    expect(standing(here, told, { ...i, work: ['edit', 'upload'] }).act?.label).toBe('Update when this finishes');
    expect(standing(here, { ...told, phase: 'newest', why: 'Rushes 0.5.0 was called back, so it was not installed.' }, i).text).toContain('called back');
  });
  it('does not call this version the newest while other computers get a newer one first', () => {
    const s = standing(here, { ...told, phase: 'newest', next: '0.5.0', why: null }, i);
    expect(s.title).toBe('Rushes 0.5.0 is out');
    expect(s.act?.id).toBe('check');
    expect(standing(here, { ...told, phase: 'newest', next: null, why: null }, i).title).toBe('You have the newest version');
  });
  it('shows only measured download progress and keeps other steps indeterminate', () => {
    const state = (phase: Told['phase'], total = 0) => standing(here, { ...told, phase, done: 3_000_000, total }, i);
    expect(state('checking').progress).toMatchObject({ done: 0, total: 0 });
    expect(state('installing').progress).toMatchObject({ done: 0, total: 0 });
    expect(state('downloading').progress?.text).toEqual('3 MB · You can keep editing.');
    expect(state('downloading', 7_000_000).progress).toMatchObject({ done: 3_000_000, total: 7_000_000, text: '3 of 7 MB · You can keep editing.' });
  });
  it('a copy the app cannot update says how to do it', () => {
    const s = standing({ ...here, newer: true, newest: '0.5.0', command: '', how: 'Open the .deb.' }, { ...told, phase: 'cannot' }, i);
    expect([s.text, s.link?.label]).toEqual(['Open the .deb.', 'Open the release page']);
  });
  it('the version line and what is copied', () => {
    expect(versionLine(here, null, false)).toEqual({ label: 'Rushes 0.4.0b2', short: '0.4.0b2', news: '' });
    expect(versionLine(here, told, false).news).toBe('Update ready');
    expect(versionLine(here, told, true).news).toBe('Reload to finish');
    expect(aboutText(here, told)).toBe('Rushes: 0.4.0b2\nBuild: abc1234\nSystem: Example OS');
    expect(aboutText(here, { ...told, version: '0.4.0-beta.1' })).toContain('Desktop app: 0.4.0b1');
  });
});

it('draws one bar in Settings and removes its number when the total disappears', async () => {
  updates.here = here;
  updates.told = { ...told, phase: 'downloading', done: 3_000_000, total: 12_000_000 };
  const view = render(UpdateSettings);
  try {
    const bar = view.getByRole('progressbar', { name: 'Downloading Rushes 0.5.0' }) as HTMLProgressElement;
    expect(bar.value / bar.max).toBe(0.25);
    expect(bar.getAttribute('aria-valuetext')).toContain('3 of 12 MB');
    updates.told = { ...told, phase: 'installing' };
    await tick();
    expect(view.getByRole('progressbar', { name: 'Installing Rushes 0.5.0' }).hasAttribute('value')).toBe(false);
    updates.told = { ...told, phase: 'failed', during: 'download', why: 'The file was not signed.' };
    await tick();
    expect(view.queryByRole('progressbar')).toBeNull();
    expect(view.getByRole('button', { name: 'Try again' })).toBeTruthy();
  } finally {
    view.unmount();
    updates.told = null;
    updates.here = null;
  }
});

describe('with the desktop app', () => {
  let u: Updates; let asked: string[];
  beforeEach(() => {
    vi.useFakeTimers();
    w.__RUSHES_UPDATES__ = 'k3y';
    notices.list = []; shell.running = [];
    asked = [];
    u = new Updates();
    u.go = (url) => asked.push(url);
    u.here = here;
  });
  afterEach(() => { delete w.__RUSHES_UPDATES__; vi.useRealTimers(); });
  const hear = (t: Partial<Told>) => { u.hear({ ...told, ...t }); u.tell(); };

  it('one press updates; the questions carry the key and keep their distance', () => {
    hear({});
    expect(card()).toMatchObject({ weight: 'card', title: 'Rushes 0.5.0 is ready' });
    notices.answer(card()!.id);
    void u.setAuto(false);
    expect(asked).toEqual(['/desktop/updates/install?key=k3y']);
    u.tell();
    expect(card()).toMatchObject({ weight: 'progress', title: 'Checking for updates', live: true });
    vi.advanceTimersByTime(500);
    expect(asked[1]).toBe('/desktop/updates/auto-off?key=k3y');
  });
  it('the nightly switch asks the app, and off offers the release as the way back', () => {
    hear({ nightly: false, phase: 'newest', next: null });
    u.setNightly(true);
    expect(u.told!.nightly).toBe(true);
    expect(asked).toEqual(['/desktop/updates/nightly-on?key=k3y']);
    hear({ nightly: false, phase: 'available', asked: true, version: '0.5.0-0.dev.20270102', next: '0.4.9' });
    expect(card()).toMatchObject({ title: 'Go back to Rushes 0.4.9', main: { label: 'Go back and restart' } });
    expect(u.standing.title).toBe('Go back to Rushes 0.4.9');
    hear({ nightly: true, phase: 'available', asked: true, version: '0.4.9', next: '0.5.0-0.dev.20270102' });
    expect(card()).toMatchObject({ title: 'Rushes 0.5.0.dev20270102 is available', link: { href: expect.stringContaining('/releases/tag/nightly') } });
  });
  it('waits for an edit, and can be told not to', () => {
    u.work = ['edit'];
    hear({});
    expect(card()!.main!.label).toBe('Update when this edit finishes');
    hear({ phase: 'waiting', asked: true });
    expect(card()).toMatchObject({ title: 'The update waits for your edit', weight: 'progress' });
    notices.answer(card()!.id);
    expect(asked.at(-1)).toContain('/stop?');
    hear({ phase: 'soon', seconds: 9, asked: true });
    expect(notices.list.find((n) => n.key === 'update-soon')!.text).toContain('9 s');
  });
  it('Later goes to the app, and the card stays away until it says so', () => {
    hear({});
    notices.dismiss(card()!.id);
    expect(asked).toEqual(['/desktop/updates/later?key=k3y']);
    u.tell();
    vi.advanceTimersByTime(500);
    expect(notices.cards).toEqual([]);
    hear({ later: false, done: 1 });
    expect(notices.cards).toHaveLength(1);
  });
  it('says what failed when somebody asked, and is quiet otherwise', () => {
    hear({ phase: 'failed', during: 'check', why: 'GitHub could not be reached.' });
    expect(card()).toBeUndefined();
    hear({ phase: 'failed', during: 'download', why: 'GitHub could not be reached.', asked: true });
    expect(card()).toMatchObject({ tone: 'error', text: 'GitHub could not be reached. Rushes works as before.' });
  });
  it('never installs for ever', () => {
    hear({});
    u.install();
    vi.advanceTimersByTime(13_000);
    expect(u.told).toMatchObject({ phase: 'failed', during: 'install' });
  });
  it('offers an automatic update on landing even before it can download', () => {
    hear({ phase: 'available', automatic: false });
    expect(notices.cards).toEqual([]);
    hear({ phase: 'available', automatic: true });
    expect(notices.cards).toMatchObject([{ main: { label: 'Update and restart' } }]);
    hear({ phase: 'available', automatic: true, later: true });
    vi.advanceTimersByTime(500);
    expect(notices.cards).toEqual([]);
  });
  it('a quiet download says nothing', () => {
    hear({ phase: 'downloading' });
    expect(notices.list).toEqual([]);
  });
});

it('without the app nothing is asked of it', async () => {
  const u = new Updates();
  u.go = vi.fn();
  u.here = here;
  const check = vi.spyOn(app.client, 'checkUpdates').mockResolvedValue({ ...here, newest: '0.5.0', newer: true });
  u.install();
  await u.check();
  expect(u.go).not.toHaveBeenCalled();
  expect(u.standing.title).toBe('Rushes 0.5.0 is out');
  check.mockRestore();
});

describe('a server that does not tell versions', () => {
  afterEach(() => vi.restoreAllMocks());
  it('has no updates to show, and one that restarts still has', async () => {
    const u = new Updates();
    const engine = vi.spyOn(app.client, 'engine');
    engine.mockRejectedValue(new TypeError('Failed to fetch'));
    await u.look();
    expect(u.shown).toBe(true);
    engine.mockRejectedValue(new ApiError(404, null));
    await u.look();
    expect(u.shown).toBe(false);
    expect(new Updates().shown).toBe(false); // the next visit does not draw it first and then take it away
    engine.mockResolvedValue(here);
    await u.look();
    expect(u.shown).toBe(true);
    expect(new Updates().shown).toBe(true);
  });
});
