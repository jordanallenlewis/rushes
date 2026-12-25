import { describe, expect, it } from 'vitest';
import { LOOK_GROUPS, STATUS_WORDS, aiNote, checkedAtFirst, lookGroups, searchSettings, settingRows, shown, targetStatus, notSetTitle, plainValue } from '../../src/lib/styleModel';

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
    expect(groups[0].rows).toEqual([{ key: 'cut.max_pause', label: 'Longest pause kept (s)', about: '', value: 0.5, from: 'profiles/mine.toml', locked: false }]);
    expect(new Set(LOOK_GROUPS.flatMap((g) => g.keys.map((k) => k.key))).size).toBe(LOOK_GROUPS.flatMap((g) => g.keys).length);
  });

  it('are searched by every word over key, value and source', () => {
    expect(searchSettings(rows.values(), 'built-in caption').map((r) => r.key)).toEqual(['captions.size']);
    const named = settingRows([{ key: 'cut.max_pause', value: 0.5, from: 'mine', label: 'Longest pause kept (s)', about: 'Pauses longer than this are tightened' }]);
    expect(searchSettings(named.values(), 'longest tightened')[0].label).toBe('Longest pause kept (s)');
    expect(searchSettings(rows.values(), '').length).toBe(4);
    expect(searchSettings(rows.values(), 'none MUSIC').map((r) => r.key)).toEqual(['sound.music']);
  });
});

describe('proposal rows', () => {
  it('are checked at first only when the words say it, never when the AI suggested it', () => {
    const row = { phrase: 'x', current: 1, proposed: 2, why: '' };
    expect([...checkedAtFirst([{ ...row, key: 'a', source: 'phrasebook', sure: true }, { ...row, key: 'b', source: 'model', sure: false }, { ...row, key: 'c', source: 'model' }])]).toEqual(['a']);
  });
  it('say what to do next when the AI is off or did not answer, and claim "no setting" only when it looked', () => {
    expect(aiNote({ ai: { state: 'failed', message: 'the AI did not finish within 60 seconds' } })).toBe('The AI did not finish within 60 seconds. Try again, or use fewer and shorter wishes.');
    expect(aiNote({ ai: { state: 'off', message: 'no AI service (llm.provider)' } })).toMatch(/Settings/);
    expect(notSetTitle({ ai: { state: 'used', message: '' } })).toBe('Not set, no sure match. Look in All settings');
    expect(notSetTitle({ ai: { state: 'failed', message: 'x' } })).toBe('Not set, no match found. Look in All settings');
  });
  it('show values in plain words', () => {
    expect([plainValue(true), plainValue('after_hook'), plainValue(0.30000001), plainValue(null)]).toEqual(['on', 'after hook', '0.3', 'not set']);
  });
  it('say how a transition looks, never its code', () => {
    const said = [{ style: 'none' }, { style: 'dissolve', duration_s: 0.4000001 }, { style: 'dip' }, { duration_s: 0.3 }, {}].map(plainValue);
    expect(said).toEqual(['straight cut', 'dissolve, 0.4 s', 'dip to black', '0.3 s', 'left to Rushes']);
  });
  it('show values as the profile file writes them, cut short', () => {
    expect(shown('none')).toBe('"none"');
    expect(shown(0.5)).toBe('0.5');
    expect(shown('x'.repeat(80), 10)).toBe(`"${'x'.repeat(8)}…`);
  });
});
