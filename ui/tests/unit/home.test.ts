import { describe, expect, it } from 'vitest';
import { HOME_FILTERS, LIST_FROM, cleanProfileDescription, compareProfiles, groupProfiles, fmtBytes, homeLayout, inFilter, profileName, projectState, runMark, stateTone, statusProgress, takeNameProblem } from '../../src/lib/home';

import { hashFor, parseHash } from '../../src/lib/app.svelte';
import { runStatusText, type RunRow } from '../../src/lib/runs';
describe('the project list display', () => {
  it('filters by state, and All shows everything', () => {
    expect(HOME_FILTERS.map((f) => f.label)).toEqual(['All', 'Running', 'Needs review', 'Done']);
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
  it('colours the state dot only where the state says something', () => {
    expect(stateTone('running')).toBe('run');
    expect(stateTone('done')).toBe('ok');
    expect(stateTone('stopped')).toBe('warn');
    expect(stateTone('review')).toBe('ask');
    expect(stateTone('new')).toBe('idle');
    expect(stateTone('empty')).toBe('idle');
  });
});
const row = (o: Partial<RunRow>): RunRow => ({ profile: 'talking-head', outdir: 'x', status: 'none', master: false, draft: false, running: null, ...o });
describe('home project state', () => {
  it.each([
    [undefined, 'Video made', 'idle'],
    [null, 'Checks needed', 'review'],
    [{ passed: 2, warned: 0, failed: 0 }, 'Done · checks passed', 'done'],
    [{ passed: 1, warned: 1, failed: 0 }, '1 warning', 'review'],
    [{ passed: 1, warned: 1, failed: 1 }, '1 check failed', 'stopped'],
  ] as const)('keeps the same result in Projects and the run switcher for %j', (checks, label, mark) => {
    const run = row({ status: 'done', master: true, checks });
    expect(projectState(1, run).label).toBe(label);
    expect(runStatusText(run)).toBe(label);
    expect(runMark(run)).toBe(mark);
  });
  it('chooses the next useful action', () => {
    expect(projectState(0, undefined).action.id).toBe('add');
    expect(projectState(2, undefined).action.id).toBe('start');
    const status = { schema: 's', take: 't', profile: 'p', stages: { a: { status: 'done' }, b: { status: 'skipped' }, c: { status: 'running' }, d: { status: 'pending' } } };
    expect(projectState(1, row({ running: 'r', status: 'partial' }), status)).toMatchObject({ kind: 'running', progress: .5, action: { id: 'watch' } });
    expect(projectState(1, row({ status: 'partial', draft: true })).kind).toBe('review');
    expect(projectState(1, row({ status: 'done', master: true }))).toMatchObject({ kind: 'done', action: { label: 'Open' } });
    expect(projectState(1, row({ status: 'failed' })).kind).toBe('stopped');
    expect(statusProgress(null)).toBeNull();
  });
});
describe('take name validation', () => {
  it.each([['my video', ''], ['', 'Give the project a name.'], ['../x', 'Start with a letter or a digit.'], ['a/b', 'Use letters, digits, spaces, dots, dashes and underscores only.'], ['x.', 'Do not end with a dot or a space.'], ['Profiles', '"Profiles" is reserved; pick another name.'], ['CON', 'That name is reserved on Windows; pick another.']])('%s', (name, result) => expect(takeNameProblem(name)).toBe(result));
  it('formats sizes', () => { expect(fmtBytes(1536)).toBe('1.5 KB'); expect(fmtBytes(5 * 1024 ** 3)).toBe('5.0 GB'); });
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
