import { beforeEach, expect, it } from 'vitest';
import { altered } from '../../src/lib/altered.svelte';
import { projectState } from '../../src/lib/home';
import { runStanding, runStatusText, type RunRow } from '../../src/lib/runs';

const row = (more: Partial<RunRow> = {}): RunRow => ({ profile: 'p', outdir: '/a/_rushes/p', status: 'done', master: true, draft: false, running: null, updated: 10, ...more });
beforeEach(() => altered.tell(row(), false));

it('a video with changes that are not in it is called Changed in the list, the sidebar and the version switcher', () => {
  altered.tell(row(), true);
  expect([projectState(1, row()).label, projectState(1, row()).standing, runStatusText(row()), runStanding(row())]).toEqual(['Changed', 'changed', 'Changed', 'changed']);
  expect(projectState(1, row({ outdir: '/b/_rushes/p' })).label).toBe('Ready');
  altered.tell(row(), false);
  expect([projectState(1, row()).label, runStanding(row())]).toEqual(['Ready', 'ready']);
});

it('says nothing of the next video, of a run that is going, or of one that waits', () => {
  altered.tell(row(), true);
  expect(projectState(1, row({ updated: 11 })).label).toBe('Ready');
  expect(runStatusText(row({ running: 'r1' }))).toBe('Building');
  expect(runStanding(row({ status: 'waiting', waits_for: 'signoff' }))).toBe('waiting');
  expect(runStanding(row({ ready: 'signoff' }))).toBe('waiting');
});
