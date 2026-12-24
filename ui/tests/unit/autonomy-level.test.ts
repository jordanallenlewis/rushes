import { beforeEach, expect, it, vi } from 'vitest';
import { AutonomyState } from '../../src/lib/autonomy.svelte';
import { writePref } from '../../src/lib/prefs';

beforeEach(() => { writePref('rushes.autonomy', ''); writePref('rushes.autonomy.profiles', ''); });
const rows = [{ name: 'quick', level: 'hands-off' }, { name: 'plain', level: '' }, { name: 'odd', level: 'never' }];

it('takes the choice made with a profile, then the profile, then the last choice', () => {
  const a = new AutonomyState();
  a.know(rows);
  expect([a.of('quick'), a.of('plain'), a.of('odd')]).toEqual(['hands-off', 'guided', 'guided']);
  a.profile = 'plain';
  a.set('hands-on');
  expect([a.level, a.of('quick'), a.of('odd')]).toEqual(['hands-on', 'hands-off', 'hands-on']);
  a.profile = 'quick';
  expect([a.level, a.lowered]).toEqual(['hands-off', 'hands-on']);
  a.set('guided');
  expect([a.level, a.lowered]).toEqual(['guided', null]);
  const later = new AutonomyState(); // the studio opened again
  later.know(rows);
  expect([later.of('quick'), later.of('plain')]).toEqual(['guided', 'guided']);
});

it('says it again when the profile changes its level, and not when it asks more', () => {
  const a = new AutonomyState();
  a.know(rows);
  a.profile = 'quick';
  a.set('hands-off');
  expect(a.lowered).toBeNull();
  a.set('hands-on');
  a.know([{ name: 'quick', level: 'guided' }]);
  expect([a.level, a.lowered]).toEqual(['guided', 'hands-on']);
  a.know([{ name: 'quick', level: 'hands-on' }]);
  expect(a.lowered).toBeNull();
});

it('is not told what the person just wrote into the profile', () => {
  const a = new AutonomyState();
  a.know(rows);
  a.profile = 'plain';
  a.set('hands-on');
  a.startsWith('plain', 'hands-off');
  expect([a.level, a.lowered, a.of('quick')]).toEqual(['hands-off', null, 'hands-off']);
  a.startsWith('plain', '');
  expect(a.level).toBe('hands-on');
});

it('asks the server once, and again after it could not be reached', async () => {
  const a = new AutonomyState();
  const profiles = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue(rows);
  await a.ready({ profiles });
  expect(a.of('quick')).toBe('guided');
  await Promise.all([a.ready({ profiles }), a.ready({ profiles })]);
  expect(a.of('quick')).toBe('hands-off');
  expect(profiles).toHaveBeenCalledTimes(2);
});
