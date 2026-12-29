import { describe, expect, it } from 'vitest';
import { entry, forInstall, forSetting, forTask, isSetupSection, languages, steps } from '../../src/lib/firstSetup';
import { names } from '../../src/lib/managed.svelte';
import { SETTINGS_SECTIONS } from '../../src/lib/settings';
import { WORK } from '../../src/lib/updateModel';
import { hashFor, parseHash } from '../../src/lib/app.svelte';

describe('the eight setup destinations', () => {
  it('every setting, installation and known task has a destination', () => {
    expect(Object.keys(forSetting).sort()).toEqual(SETTINGS_SECTIONS.map(s => s.id).sort());
    expect(Object.keys(forInstall).sort()).toEqual(Object.keys(names).sort());
    expect(Object.keys(forTask).sort()).toEqual(Object.keys(WORK).sort());
    expect(SETTINGS_SECTIONS.filter(s => s.label === 'Updates')).toHaveLength(1);
    for (const map of [forSetting, forInstall, forTask]) {
      for (const [id, step] of Object.entries(map)) {
        expect(isSetupSection(id)).toBe(true);
        expect(entry(id, { done: true })).toBe(step);
      }
    }
  });
  it('reopens a draft, starts over after completion and honours a repair link', () => {
    expect(entry(undefined, { done: false, step: 'taste' })).toBe('taste');
    expect(entry(undefined, { done: true, step: 'taste' })).toBe('language');
    expect(entry('models', { done: false, step: 'video' })).toBe('speech');
    expect(isSetupSection('other')).toBe(false);
    expect(isSetupSection('constructor')).toBe(false);
    for (const { id } of steps) expect(parseHash(hashFor({ view: 'setup', section: id })).section).toBe(id);
  });
  it('offers automatic speech detection, English, and the other 13 languages with both Chinese scripts', () => {
    expect(languages[0][0]).toBe('auto');
    expect(new Set(languages.slice(1).map(([code]) => code.split('-')[0])).size).toBe(14);
  });
});
