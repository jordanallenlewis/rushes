import { describe, expect, it } from 'vitest';
import { fmtBytes, projectState, statusProgress, takeNameProblem } from '../../src/lib/home';
import { hashFor, parseHash } from '../../src/lib/app.svelte';
import type { RunRow } from '../../src/lib/runs';
const row = (o: Partial<RunRow>): RunRow => ({ profile: 'talking-head', outdir: 'x', status: 'none', master: false, draft: false, running: null, ...o });
describe('home project state', () => {
  it('chooses the next useful action', () => {
    expect(projectState(0, undefined).action.id).toBe('add');
    expect(projectState(2, undefined).action.id).toBe('start');
    const status = { schema: 's', take: 't', profile: 'p', stages: { a: { status: 'done' }, b: { status: 'skipped' }, c: { status: 'running' }, d: { status: 'pending' } } };
    expect(projectState(1, row({ running: 'r', status: 'partial' }), status)).toMatchObject({ kind: 'running', progress: .5, action: { id: 'watch' } });
    expect(projectState(1, row({ status: 'partial', draft: true })).kind).toBe('review');
    expect(projectState(1, row({ status: 'done', master: true })).kind).toBe('done');
    expect(projectState(1, row({ status: 'failed' })).kind).toBe('stopped');
    expect(statusProgress(null)).toBeNull();
  });
});
describe('take name validation', () => {
  it.each([['my video', ''], ['', 'Give the project a name.'], ['../x', 'Start with a letter or a digit.'], ['a/b', 'Use letters, digits, spaces, dots, dashes and underscores only.'], ['x.', 'Do not end with a dot or a space.'], ['Profiles', '"Profiles" is reserved; pick another name.'], ['CON', 'That name is reserved on Windows; pick another.']])('%s', (name, result) => expect(takeNameProblem(name)).toBe(result));
  it('formats sizes', () => { expect(fmtBytes(1536)).toBe('1.5 KB'); expect(fmtBytes(5 * 1024 ** 3)).toBe('5.0 GB'); });
});
describe('new-project routes', () => { it('round trips', () => { expect(parseHash('#/new/my%20video')).toMatchObject({ view: 'new', take: 'my video' }); expect(hashFor({ view: 'new', take: 'my video' })).toBe('#/new/my%20video'); }); });
