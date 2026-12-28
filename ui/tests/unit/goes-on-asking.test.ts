import { expect, it } from 'vitest';
import { goesOnAsking } from '../../src/lib/autonomy.svelte';
import { endedSince, needsAnswer } from '../../src/lib/happenings';
import { projectState } from '../../src/lib/home';
import type { Run } from '../../src/lib/types';
type RunRow = Parameters<typeof projectState>[1];

it('a run that waits for a sign-off goes on asking on a page that is not hands-on (#1062)', () => {
  const waits = { waits_for: 'signoff' };
  expect(goesOnAsking({ profile: 'p' }, waits)).toEqual({ profile: 'p', signoff: true });
  expect(goesOnAsking({ profile: 'p', no_signoff: true }, waits)).toEqual({ profile: 'p', no_signoff: true });
  expect(goesOnAsking({ profile: 'p' }, null)).toEqual({ profile: 'p' });
  expect(goesOnAsking({ profile: 'p' }, { waits_for: 'storyboard' })).toEqual({ profile: 'p' });
  expect(goesOnAsking({ profile: 'p' }, waits, false)).toEqual({ profile: 'p' });
});

it('a run that waits is news that asks, and a project that waits says so', () => {
  const run = { run_id: 'a', state: 'waiting', envelope: { data: { waits_for: 'signoff', group: 'cut' }, error: { kind: 'gate_failed', message: 'x' } } } as unknown as Run;
  expect(endedSince([{ ...run, state: 'checking' }], [run])).toEqual([{ run, kind: 'answer' }]);
  expect(needsAnswer(run)).toBe('signoff');
  expect(projectState(1, { status: 'waiting', running: false } as unknown as RunRow).label).toBe('Waiting for you');
});
