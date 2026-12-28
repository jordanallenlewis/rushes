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
const edits = [{ take: 'Talk', profile: 'base', reason: 'signoff' as const, steps: ['transcribe', 'bokeh'] }];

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
  it('withholds the manual command during review and explains the risk even on a page left open across an update', () => {
    const v = { ...here, newer: true, newest: '0.5.0', edits };
    const s = standing(v, null, i);
    expect(s.title).toBe('Update after this edit');
    expect(s.command).toBeUndefined();
    expect(s.text).toContain('Talk (base) waits for sign-off');
    expect(standing(v, null, { ...i, oldPage: true }).text).toContain('Transcript, Blur');
    expect(standing({ ...v, edits: [] }, null, i).command).toBe(here.command);
    // by the name the studio shows, not the one of its folder
    expect(standing({ ...v, edits: [{ ...edits[0], name: 'My garden film' }] }, null, i).text).toContain('My garden film (base) waits for sign-off');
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
  it('names the project and finished steps in the card and settings until the last sign-off and render', async () => {
    const going = vi.spyOn(app.client, 'going').mockResolvedValue({ busy: true, closed: false, work: [{ kind: 'edit', count: 1 }], edits });
    try {
      u.told = { ...told, summary: 'A new release.' };
      await u.lookAtWork();
      u.tell();
      expect(card()?.main?.label).toBe('Update after this edit');
      expect(u.standing.act?.label).toBe('Update after this edit');
      expect(card()?.text).toContain('Talk (base) waits for sign-off');
      expect(u.standing.text).toContain('Transcript, Blur');
      notices.answer(card()!.id);
      expect(asked.at(-1)).toContain('/install?');
      expect(u.told.phase).toBe('waiting');
      going.mockResolvedValue({ busy: false, closed: false, work: [], edits: [] });
      await u.lookAtWork();
      u.tell();
      expect(card()?.text).not.toContain('Talk');
    } finally { going.mockRestore(); }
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
  it('also waits when retrying an update during a review', () => {
    u.here = { ...here, edits };
    hear({ phase: 'failed', during: 'install', why: 'Not enough space.', asked: true });
    expect(card()?.text).toContain('Not enough space. Talk (base) waits for sign-off');
    expect(card()?.main?.label).toBe('Update after this edit');
    expect(u.standing.act?.label).toBe('Update after this edit');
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

it('offers the manual instructions again only after the edit finishes', () => {
  const u = new Updates();
  const version = { ...here, newer: true, newest: '0.6.0', auto: true };
  u.here = { ...version, edits };
  u.tell();
  expect(card()?.main?.label).toBe('Update after this edit');
  notices.answer(card()!.id);
  const back = new Updates();
  notices.list = [];
  back.here = { ...version, edits: [{ ...edits[0], reason: 'running' }] };
  back.tell();
  expect(card()).toBeUndefined();
  back.here = version;
  back.tell();
  expect(card()?.main?.label).toBe('How to update');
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
