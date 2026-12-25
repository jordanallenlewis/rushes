import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../src/lib/api';
import { app } from '../../src/lib/app.svelte';
import { notices } from '../../src/lib/notices.svelte';
import { shell } from '../../src/lib/shell.svelte';
import { aboutText, plainVersion, standing, versionLine, type Told, type VersionState } from '../../src/lib/updateModel';
import { Updates } from '../../src/lib/updates.svelte';
import type { Run } from '../../src/lib/types';

const here: VersionState = { version: '0.4.0b2', build: 'abc1234', system: 'Example OS', method: 'pip', how: 'Close Rushes.', command: 'pip install -U rushes', auto: false, checked: null, newest: null, newer: false, summary: '', url: 'u', notes: 'n', why: null, page: null, here: true };
const told: Told = { phase: 'ready', version: '0.4.0-beta.2', next: '0.5.0', summary: null, done: 0, total: 0, asked: false, during: null, why: null, seconds: 0, checked: 1, auto: true, later: false };
const w = window as unknown as { __RUSHES_UPDATES__?: string };
const card = () => notices.list.find((n) => n.key === 'update');

describe('words', () => {
  const i = { checking: false, oldPage: false, work: [], ago: () => '5 min ago' };
  it('one spelling of a version', () => {
    expect(['0.4.0-beta.2', 'v0.4.0', '0.4.0-rc.1', '0.4.0b2'].map(plainVersion)).toEqual(['0.4.0b2', '0.4.0', '0.4.0rc1', '0.4.0b2']);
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
    expect(card()).toMatchObject({ weight: 'progress', title: 'Installing Rushes 0.5.0', live: true });
    vi.advanceTimersByTime(500);
    expect(asked[1]).toBe('/desktop/updates/auto-off?key=k3y');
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
  it('an edit that would lose finished steps comes first, unless the person says now', async () => {
    const edits = [{ take: 'trip', profile: 'p', name: 'My trip', running: false, again: ['bokeh'], names: ['Blur'] }];
    const say = 'Updating now makes 1 finished step of “My trip” again: blur.';
    const sent: unknown[] = [];
    const losing = vi.spyOn(app.client, 'updateLoses').mockImplementation(async (b) => { sent.push(b); return { edits, say, waits: !!b.wait }; });
    const going = vi.spyOn(app.client, 'going').mockResolvedValue({ busy: false, closed: false, work: [] });
    hear({ steps: { bokeh: 1 } });
    await vi.advanceTimersByTimeAsync(0);
    u.tell();
    expect(sent).toEqual([{ steps: { bokeh: 1 } }]);
    expect(card()).toMatchObject({ text: say, main: { label: 'Update after this edit' } });
    expect(u.standing).toMatchObject({ text: say, act: { id: 'after', main: true }, other: { id: 'now', label: 'Update now' } });

    await u.after();
    expect(sent.at(-1)).toEqual({ steps: { bokeh: 1 }, wait: true });
    expect(asked).toEqual(['/desktop/updates/install?key=k3y']);
    expect(u.standing).toMatchObject({ title: 'The update waits for your open edit', other: { id: 'now' } });

    await u.now();
    vi.advanceTimersByTime(500);
    expect(sent.at(-1)).toEqual({ steps: { bokeh: 1 }, wait: false });
    expect([u.loses, asked.slice(1)]).toEqual([null, ['/desktop/updates/install-now?key=k3y']]); // also for an edit that begins now
    hear({ steps: { bokeh: 1 }, next: '0.5.0' });
    expect(u.standing.act).toMatchObject({ id: 'install', label: 'Update and restart' });
    losing.mockRestore(); going.mockRestore();
  });
  const LOSES = { edits: [{ take: 'trip', profile: 'p', name: 'My trip', running: false, again: ['bokeh'], names: ['Blur'] }], say: 'Updating now makes 1 finished step again.' };
  it.each([['no answer', () => Promise.reject(new Error('gone'))], ['not noted', () => Promise.resolve({ ...LOSES, waits: false })]])('after this edit: %s installs nothing', async (_, answer) => {
    const going = vi.spyOn(app.client, 'going').mockResolvedValue({ busy: false, closed: false, work: [] });
    const error = vi.spyOn(app, 'error').mockImplementation(() => undefined);
    const losing = vi.spyOn(app.client, 'updateLoses').mockResolvedValue({ ...LOSES, waits: false });
    hear({});
    await vi.advanceTimersByTimeAsync(0);
    losing.mockImplementation(answer);
    await u.after();
    await vi.advanceTimersByTimeAsync(1000);
    expect([asked, u.told!.phase, error.mock.calls.length]).toEqual([[], 'ready', 1]);
    losing.mockImplementation(() => Promise.reject(new Error('gone')));
    await u.now();
    expect([asked, u.told!.phase, u.loses]).toEqual([[], 'ready', LOSES.say]); // the choice is still open
    for (const m of [losing, going, error]) m.mockRestore();
  });
  it('now goes past the edits, and says so to the app', async () => {
    const going = vi.spyOn(app.client, 'going').mockResolvedValue({ busy: false, closed: false, work: [] });
    const losing = vi.spyOn(app.client, 'updateLoses').mockResolvedValue({ ...LOSES, waits: false });
    hear({});
    await vi.advanceTimersByTimeAsync(0);
    await u.now();
    expect(asked).toEqual(['/desktop/updates/install-now?key=k3y']);
    losing.mockRestore(); going.mockRestore();
  });
  it('an app that starts anew goes on waiting for the edit, and never by itself past "Later"', async () => {
    const going = vi.spyOn(app.client, 'going').mockResolvedValue({ busy: true, closed: false, work: [{ kind: 'person', count: 1 }] });
    const losing = vi.spyOn(app.client, 'updateLoses').mockResolvedValue({ ...LOSES, waits: true });
    hear({ later: true });
    await vi.advanceTimersByTimeAsync(10);
    expect(asked).toEqual([]);
    hear({ phase: 'idle' });
    losing.mockResolvedValue({ edits: [], say: null, waits: true });
    hear({});
    await vi.advanceTimersByTimeAsync(10);
    expect(asked).toEqual([]); // the edit is finished: the card asks before it restarts
    hear({ phase: 'idle' });
    losing.mockResolvedValue({ ...LOSES, waits: true });
    hear({});
    await vi.advanceTimersByTimeAsync(10);
    expect(asked).toEqual(['/desktop/updates/install?key=k3y']);
    losing.mockRestore(); going.mockRestore();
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

it('an installation updated by hand hears of it before the command', async () => {
  const u = new Updates();
  u.here = { ...here, newest: '0.5.0', newer: true };
  const losing = vi.spyOn(app.client, 'updateLoses').mockResolvedValue({ edits: [], say: 'Updating now makes 2 finished steps of “My trip” again: blur, render.', waits: false });
  await u.lookAtEdits();
  expect(losing).toHaveBeenCalledWith({});
  expect(u.standing).toMatchObject({ text: expect.stringContaining('Finish the edit first'), other: { id: 'now' } });
  expect(u.standing.command).toBeUndefined();
  await u.now();
  expect(u.standing.command).toBe('pip install -U rushes');
  losing.mockRestore();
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
