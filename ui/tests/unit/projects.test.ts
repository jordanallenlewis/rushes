import { describe, expect, it } from 'vitest';
import { deletedText, removedText, visibleTakes, splitDelete, expiresText, freesText, projectName, tabTitle } from '../../src/lib/projects';
import type { RunRow } from '../../src/lib/runs';

const row = (o: Partial<RunRow>): RunRow => ({ profile: 'talking-head', outdir: 'x', status: 'done', master: true, draft: false, running: null, ...o });

describe('project names (#256)', () => {
  it('uses the video title once the package stage chose it', () => {
    expect(projectName('take-03', row({ name: 'How I run agents at home', name_source: 'title' }))).toEqual({ name: 'How I run agents at home', untitled: false, source: 'title' });
  });
  it('a manual name wins and is shown as is', () => {
    expect(projectName('take-03', row({ name: 'Team demo', name_source: 'manual', title: 'Auto title' })).name).toBe('Team demo');
  });
  it('before a title exists, and on an older serve, the take name stands in, untitled', () => {
    expect(projectName('take-03', row({ name: 'take-03', name_source: 'take' }))).toEqual({ name: 'take-03', untitled: true, source: 'take' });
    expect(projectName('take-03', row({}))).toMatchObject({ name: 'take-03', untitled: true });
    expect(projectName('take-03', undefined)).toMatchObject({ name: 'take-03', untitled: true });
  });
  it('names the browser tab after the project', () => {
    expect(tabTitle('Team demo')).toBe('Team demo · Rushes');
    expect(tabTitle(null)).toBe('Projects · Rushes');
  });
});

describe('deleting projects (#257)', () => {
  it('holds back a whole take while any of its runs is running, never part of it', () => {
    const items = [
      { take: 'a', profile: 'talking-head' },
      { take: 'a', profile: 'screen-tutorial', running: true },
      { take: 'b', profile: 'talking-head' },
    ];
    const { go, held } = splitDelete(items);
    expect(go.map((i) => `${i.take}/${i.profile}`)).toEqual(['b/talking-head']);
    expect(held.map((i) => `${i.take}/${i.profile}`)).toEqual(['a/talking-head', 'a/screen-tutorial']);
    expect(splitDelete([{ take: 'a', profile: 'x', running: true }]).go).toEqual([]);
  });
  it('words the dialog and the toast', () => {
    expect(freesText(5 * 1024 ** 3)).toBe('Frees 5.0 GB');
    expect(freesText(null)).toBeNull();
    expect(deletedText(['One'])).toBe('Deleted One');
    expect(deletedText(['One', 'Two'])).toBe('Deleted 2 projects');
    expect(expiresText({ expires: 1000 + 6.5 * 86400 }, 1000)).toBe('removed in 6 days');
    expect(expiresText({ expires: 1000 + 1.2 * 86400 }, 1000)).toBe('removed in 1 day');
    expect(expiresText({ expires: 1000 + 3600 }, 1000)).toBe('removed today');
  });
});

describe('hidden takes (#268)', () => {
  const takes = [{ take: 'a', hidden: true }, { take: 'b' }, { take: 'c', hidden: false }];
  it('the list leaves hidden takes out, the Hidden filter shows only them', () => {
    expect(visibleTakes(takes, false).map((t) => t.take)).toEqual(['b', 'c']);
    expect(visibleTakes(takes, true).map((t) => t.take)).toEqual(['a']);
  });
  it('an older serve (no hidden flag) shows everything in the list', () => {
    expect(visibleTakes([{ take: 'a', hidden: undefined }], false)).toHaveLength(1);
  });
  it('says what was removed', () => {
    expect(removedText('Team demo')).toBe('Removed Team demo from the list');
  });
});
