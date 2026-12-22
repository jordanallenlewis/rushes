import { describe, expect, it } from 'vitest';
import { LOOK_GROUPS, STATUS_WORDS, acceptedKeys, lookGroups, searchSettings, settingRows, shown, targetStatus } from '../../src/lib/styleModel';

describe('style targets', () => {
  it('read as on target, too high, too low or not measured', () => {
    expect(targetStatus({ measured: 9, direction: null })).toBe('ok');
    expect(targetStatus({ measured: 12, direction: 'lower' })).toBe('high');
    expect(targetStatus({ measured: 4, direction: 'higher' })).toBe('low');
    expect(targetStatus({ measured: null, direction: null })).toBe('unmeasured');
    expect(Object.keys(STATUS_WORDS)).toEqual(['ok', 'high', 'low', 'unmeasured']);
  });
});

describe('settings', () => {
  const rows = settingRows([
    { key: 'cut.max_pause', value: 0.5, from: 'profiles/mine.toml' },
    { key: 'sound.music', value: 'none', from: 'profiles/mine.toml [locked]' },
    { key: 'captions.size', value: 0.05, from: 'base (built-in)' },
    { key: 'picture.lut', value: '', from: 'base (built-in)' },
  ]);

  it('take the lock from explain and keep the source without it', () => {
    expect(rows.get('sound.music')).toMatchObject({ locked: true, from: 'profiles/mine.toml', value: 'none' });
    expect(rows.get('cut.max_pause')?.locked).toBe(false);
  });

  it('that shape the look come first, in plain words, leaving out keys the profile lacks', () => {
    const groups = lookGroups(rows);
    expect(groups.map((g) => g.group.id)).toEqual(['pacing', 'captions', 'sound']);
    expect(groups[0].rows).toEqual([{ key: 'cut.max_pause', label: 'Longest pause kept (s)', value: 0.5, from: 'profiles/mine.toml', locked: false }]);
    expect(new Set(LOOK_GROUPS.flatMap((g) => g.keys.map((k) => k.key))).size).toBe(LOOK_GROUPS.flatMap((g) => g.keys).length);
  });

  it('are searched by every word over key, value and source', () => {
    expect(searchSettings(rows.values(), 'built-in caption').map((r) => r.key)).toEqual(['captions.size']);
    expect(searchSettings(rows.values(), '').length).toBe(4);
    expect(searchSettings(rows.values(), 'none MUSIC').map((r) => r.key)).toEqual(['sound.music']);
  });
});

describe('proposal rows', () => {
  it('are all accepted until one is unchecked', () => {
    expect(acceptedKeys(['a', 'b', 'c'], new Set())).toEqual(['a', 'b', 'c']);
    expect(acceptedKeys(['a', 'b', 'c'], new Set(['b']))).toEqual(['a', 'c']);
  });
  it('show values as the profile file writes them, cut short', () => {
    expect(shown('none')).toBe('"none"');
    expect(shown(0.5)).toBe('0.5');
    expect(shown('x'.repeat(80), 10)).toBe(`"${'x'.repeat(8)}…`);
  });
});
