import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readPref, writePref } from '../../src/lib/prefs';
import { theme, themeChoice, themeFor } from '../../src/lib/theme.svelte';
import { studio, studioLight } from '../../src/lib/tokens';

function forget() {
  localStorage.clear();
  for (const c of document.cookie.split('; ')) document.cookie = `${c.split('=')[0]}=; path=/; max-age=0`;
}
beforeEach(forget);

describe('preferences', () => {
  it('survive a new port: the cookie carries them when localStorage (one per port) is empty', () => {
    writePref('rushes.theme', 'light');
    localStorage.clear();
    expect(readPref('rushes.theme')).toBe('light');
  });
  it('take the cookie over a localStorage left behind by an earlier start on the same port', () => {
    writePref('rushes.theme', 'dark');
    localStorage.setItem('rushes.theme', 'light');
    expect(readPref('rushes.theme')).toBe('dark');
  });
  it('still read a choice made before the cookie existed', () => {
    localStorage.setItem('rushes.autonomy', 'hands-on');
    expect(readPref('rushes.autonomy')).toBe('hands-on');
    expect(readPref('rushes.none')).toBeNull();
  });
});

describe('theme', () => {
  it('reads every stored word as a choice, and follows the system for anything else', () => {
    expect(['system', 'light', 'dark', 'studio', null, 'console'].map(themeChoice)).toEqual(['system', 'light', 'dark', 'dark', 'system', 'system']);
  });
  it('follows the system only while nothing is picked', () => {
    expect(themeFor('system', true)).toBe('light');
    expect(themeFor('system', false)).toBe('studio');
    expect(themeFor('dark', true)).toBe('studio');
    expect(themeFor('light', false)).toBe('light');
  });
  it('changes with the system while it runs, until the user picks one', () => {
    let light = false;
    let changed = () => {};
    vi.stubGlobal('matchMedia', () => ({ get matches() { return light; }, addEventListener: (_: string, f: () => void) => (changed = f) }));
    theme.start();
    const root = document.documentElement;
    expect(root.style.getPropertyValue('--c-bg')).toBe(studio.bg);
    light = true;
    changed();
    expect(root.style.getPropertyValue('--c-bg')).toBe(studioLight.bg);
    expect(root.dataset.theme).toBe('light');
    theme.set('dark');
    changed();
    expect(root.dataset.theme).toBe('studio');
    expect(readPref('rushes.theme')).toBe('dark');
    vi.unstubAllGlobals();
  });
});
