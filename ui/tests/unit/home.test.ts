import { describe, expect, it } from 'vitest';
import { HOME_FILTERS, LIST_FROM, cleanProfileDescription, compareProfiles, groupProfiles, fmtBytes, homeLayout, inFilter, profileName, projectState, suggestTakeName, takeNameProblem } from '../../src/lib/home';

import { hashFor, parseHash } from '../../src/lib/app.svelte';
import type { RunRow } from '../../src/lib/runs';
import { MARKS } from '../../src/lib/standing';
describe('the project list display', () => {
  it('filters by state, and All shows everything', () => {
    expect(HOME_FILTERS.map((f) => f.label)).toEqual(['All', 'Building', 'Waiting for you', 'Ready']);
    expect(inFilter('all', 'stopped')).toBe(true);
    expect(inFilter('running', 'running')).toBe(true);
    expect(inFilter('review', 'done')).toBe(false);
    expect(inFilter('done', 'done')).toBe(true);
  });
  it('is a grid for a few projects and rows from eight on, unless one was chosen', () => {
    expect(homeLayout(null, LIST_FROM - 1)).toBe('grid');
    expect(homeLayout(null, LIST_FROM)).toBe('list');
    expect(homeLayout('grid', 40)).toBe('grid');
    expect(homeLayout('list', 1)).toBe('list');
    expect(homeLayout('tiles', 2)).toBe('grid');
  });
  it('gives what asks for something different another mark: ready, waiting, stopped and not started', () => {
    const standing = (r: Partial<RunRow> | undefined, files = 1) => projectState(files, r && row(r)).standing;
    const four = [standing({ status: 'done', master: true }), standing({ status: 'partial', draft: true }), standing({ status: 'failed', interrupted: true }), standing(undefined)];
    expect(four).toEqual(['ready', 'waiting', 'stopped', 'new']);
    expect(new Set(four.map((id) => MARKS[id])).size).toBe(4);
    expect(projectState(1, row({ running: 'r' }), null, 0, true).label).toBe('Paused');
    expect(projectState(1, row({ status: 'done', master: true, warned: ['shot_rhythm'] }))).toMatchObject({ label: 'Ready', remark: '1 thing to check: shot rhythm' });
  });
});
const row = (o: Partial<RunRow>): RunRow => ({ profile: 'talking-head', outdir: 'x', status: 'none', master: false, draft: false, running: null, ...o });
describe('home project state', () => {
  it('chooses the next useful action', () => {
    expect(projectState(0, undefined)).toMatchObject({ kind: 'empty', label: 'No footage yet', action: { id: 'add', label: 'Add footage' } });
    expect(projectState(0, undefined, null, 1).label).toBe('No video yet'); // only sound
    expect(projectState(2, undefined).action.id).toBe('start');
    expect(projectState(1, row({ running: 'r', status: 'partial' }), { progress: .5, left: 60, text: 'about 1 min left' })).toMatchObject({ kind: 'running', label: 'Building 50%', progress: .5, action: { id: 'watch' } });
    expect(projectState(1, row({ running: 'r', status: 'partial' }))).toMatchObject({ kind: 'running', label: 'Building', progress: null });
    expect(projectState(1, row({ status: 'partial', draft: true })).kind).toBe('review');
    expect(projectState(1, row({ status: 'done', master: true }))).toMatchObject({ kind: 'done', action: { label: 'Open' } });
    expect(projectState(1, row({ status: 'failed' })).kind).toBe('stopped');
    expect(projectState(1, row({ status: 'waiting', waits_for: 'storyboard', storyboard: true }))).toMatchObject({ kind: 'waiting', label: 'Waiting for your storyboard', action: { id: 'storyboard', label: 'Open storyboard' } });
    expect(projectState(1, row({ status: 'waiting', waits_for: 'storyboard', storyboard: false })).action.label).toBe('Make storyboard');
    expect(projectState(1, row({ status: 'waiting', waits_for: 'signoff', master: true }))).toMatchObject({ kind: 'waiting', label: 'Waiting for you', action: { id: 'review' } });
    expect(projectState(1, row({ status: 'failed', master: true, checks_failed: 6 }))).toMatchObject({ kind: 'checks', label: '6 checks failed', action: { id: 'checks' } });
    for (const more of [{ status: 'done', master: true }, { status: 'partial' }, { status: 'failed', master: true, checks_failed: 6 }]) for (const [ready, label] of [['storyboard', 'Storyboard approved'], ['signoff', 'All signed']] as const) expect(projectState(1, row({ ...more, ready }))).toMatchObject({ kind: 'waiting', label, action: { id: 'resume', label: 'Make the video' } });
    expect(projectState(1, row({ status: 'failed', interrupted: false })).label).toBe('Failed');
    expect(projectState(1, row({ status: 'failed', interrupted: true })).label).toBe('Stopped');
    expect(['waiting', 'checks', 'review'].every((kind) => inFilter('review', kind as never))).toBe(true);
  });
});
describe('take name validation', () => {
  it.each([['my video', ''], ['', 'Give the project a name.'], ['../x', 'Start with a letter or a digit.'], ['a/b', 'Use letters, digits, spaces, dots, dashes and underscores only.'], ['x.', 'Do not end with a dot or a space.'], ['Profiles', '"Profiles" is reserved; pick another name.'], ['CON', 'That name is reserved on Windows; pick another.']])('%s', (name, result) => expect(takeNameProblem(name)).toBe(result));
  it('formats sizes', () => { expect(fmtBytes(1536)).toBe('1.5 KB'); expect(fmtBytes(5 * 1024 ** 3)).toBe('5.0 GB'); });
  it('uses the browser local date in suggested names', () => { expect(suggestTakeName(new Date(2026, 11, 11, 23, 30))).toBe('video-2026-12-11'); });
});
describe('profile presentation', () => {
  it('uses friendly names with a title-case fallback', () => {
    expect(profileName('talking-head')).toBe('Talking head');
    expect(profileName('my_custom-profile')).toBe('My Custom Profile');
  });
  it('removes implementation-status notes from descriptions', () => {
    expect(cleanProfileDescription('Cuts a conversation (v0.1 stub; more on the roadmap).')).toBe('Cuts a conversation.');
    expect(cleanProfileDescription('A complete profile (for interviews).')).toBe('A complete profile (for interviews).');
  });
  it('sorts Talking head first, then by friendly name', () => {
    expect(['vlog', 'screen-tutorial', 'talking-head', 'gameplay'].sort(compareProfiles)).toEqual(['talking-head', 'gameplay', 'screen-tutorial', 'vlog']);
  });
});
describe('new-project routes', () => { it('round trips', () => { expect(parseHash('#/new/my%20video')).toMatchObject({ view: 'new', take: 'my video' }); expect(hashFor({ view: 'new', take: 'my video' })).toBe('#/new/my%20video'); }); });
describe('profiles in groups', () => {
  it('lists every profile once: your own first, then what most people film', () => {
    const rows = ['vlog', 'zebra', 'screen-lesson', 'talk-to-camera', 'talking-head', 'my-show'].map((name) => ({ name }));
    expect(groupProfiles(rows).map((g) => [g.name, g.items.map((r) => r.name)])).toEqual([
      ['Yours', ['my-show', 'zebra']],
      ['Someone talking', ['talking-head', 'talk-to-camera']],
      ['A screen or a product', ['screen-lesson']],
      ['Out and about, at work or in a game', ['vlog']],
    ]);
  });
});
