import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readPref, writePref } from '../../src/lib/prefs';
import { appearance, parseTheme, STORE } from '../../src/lib/theme.svelte';
import { THEMES } from '../../src/lib/tokens';

type Listener = () => void;
/** A matchMedia whose answer the test can change, as the OS does when it switches to light or dark. */
function fakeMedia(light: boolean) {
  const listeners = new Set<Listener>();
  const mq = {
    matches: light,
    addEventListener: (_: string, f: Listener) => listeners.add(f),
    removeEventListener: (_: string, f: Listener) => listeners.delete(f),
  };
  vi.stubGlobal('matchMedia', () => mq);
  return { set(v: boolean) { mq.matches = v; listeners.forEach((f) => f()); }, listeners };
}
const html = () => document.documentElement;
const attrs = () => Object.fromEntries(['data-theme', 'data-contrast', 'data-density', 'data-motion'].map((n) => [n, html().getAttribute(n)]));
const liveMeta = () => document.querySelector<HTMLMetaElement>('meta[name="theme-color"][data-live]');
/** Run public/theme.js as the page does, before anything else. */
function prePaint() {
  new Function(readFileSync(join(process.cwd(), 'public/theme.js'), 'utf8'))();
}
/** Forget every preference: what a browser that never saw the studio has. */
function forget() {
  localStorage.clear();
  for (const c of document.cookie.split('; ')) if (c) document.cookie = `${c.split('=')[0]}=; path=/; max-age=0`;
}

let stop: (() => void) | undefined;
beforeEach(() => {
  forget();
  for (const n of Object.keys(attrs())) html().removeAttribute(n);
  document.head.querySelectorAll('meta[name="theme-color"]').forEach((m) => m.remove());
});
afterEach(() => {
  stop?.();
  stop = undefined;
  vi.unstubAllGlobals();
});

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

describe('theme setting', () => {
  it('defaults to System: no attribute, so the stylesheet follows the OS', () => {
    fakeMedia(false);
    stop = appearance.init();
    expect(appearance.theme).toBe('system');
    expect(html().hasAttribute('data-theme')).toBe(false);
    expect(appearance.mode).toBe('dark');
  });

  it('System follows an OS switch live', () => {
    const os = fakeMedia(false);
    stop = appearance.init();
    os.set(true);
    expect(appearance.mode).toBe('light');
    expect(html().hasAttribute('data-theme')).toBe(false);
    os.set(false);
    expect(appearance.mode).toBe('dark');
  });

  it('Dark and Light are kept, win over the OS, and colour the browser chrome', () => {
    const os = fakeMedia(false);
    stop = appearance.init();
    appearance.setTheme('light');
    expect(html().dataset.theme).toBe('light');
    expect(readPref(STORE.theme)).toBe('light');
    expect(liveMeta()?.content).toBe(THEMES.light.bg);
    os.set(true);
    os.set(false);
    expect(appearance.mode).toBe('light');
    appearance.setTheme('system');
    expect(html().hasAttribute('data-theme')).toBe(false);
    expect(readPref(STORE.theme)).toBe('system');
    expect(liveMeta()).toBeNull(); // the media metas of index.html colour it now
  });

  it('a pick survives a restart on another port, and going back to System does too', () => {
    fakeMedia(false);
    stop = appearance.init();
    appearance.setTheme('light');
    stop();
    localStorage.clear(); // what another port sees
    stop = appearance.init();
    expect(appearance.theme).toBe('light');
    expect(html().dataset.theme).toBe('light');

    // the earlier port still has "light" in its localStorage: System must not lose to it there
    appearance.setTheme('system');
    stop();
    localStorage.setItem(STORE.theme, 'light');
    stop = appearance.init();
    expect(appearance.theme).toBe('system');
  });

  it('reads the saved settings, and "studio" (the old name of dark) is Dark', () => {
    fakeMedia(true);
    localStorage.setItem(STORE.theme, 'studio');
    localStorage.setItem(STORE.contrast, 'more');
    localStorage.setItem(STORE.density, 'comfortable');
    localStorage.setItem(STORE.motion, 'reduce');
    stop = appearance.init();
    expect(attrs()).toEqual({ 'data-theme': 'dark', 'data-contrast': 'more', 'data-density': 'comfortable', 'data-motion': 'reduce' });
    expect(appearance.mode).toBe('dark');
    expect(['system', 'light', 'dark', 'studio', null, 'console', 'nonsense'].map(parseTheme)).toEqual(['system', 'light', 'dark', 'dark', 'system', 'system', 'system']);
  });

  it('contrast, density and motion are one attribute each, absent at the default, and kept by the cookie', () => {
    fakeMedia(false);
    stop = appearance.init();
    appearance.setContrast('more');
    appearance.setDensity('comfortable');
    appearance.setMotion('reduce');
    expect(attrs()).toEqual({ 'data-theme': null, 'data-contrast': 'more', 'data-density': 'comfortable', 'data-motion': 'reduce' });
    localStorage.clear();
    expect([STORE.contrast, STORE.density, STORE.motion].map(readPref)).toEqual(['more', 'comfortable', 'reduce']);
    appearance.setContrast('normal');
    appearance.setDensity('compact');
    appearance.setMotion('system');
    expect(attrs()).toEqual({ 'data-theme': null, 'data-contrast': null, 'data-density': null, 'data-motion': null });
  });

  it('follows a change made in another window of the app', () => {
    fakeMedia(false);
    stop = appearance.init();
    writePref(STORE.theme, 'light');
    window.dispatchEvent(new StorageEvent('storage', { key: STORE.theme, newValue: 'light' }));
    expect(appearance.theme).toBe('light');
    expect(html().dataset.theme).toBe('light');
  });

  it('stops listening when it is cleaned up', () => {
    const os = fakeMedia(false);
    appearance.init()();
    expect(os.listeners.size).toBe(0);
  });
});

describe('public/theme.js (before the first paint)', () => {
  const cases: Record<string, string>[] = [
    {},
    { [STORE.theme]: 'light' },
    { [STORE.theme]: 'dark', [STORE.contrast]: 'more' },
    { [STORE.theme]: 'studio', [STORE.density]: 'comfortable', [STORE.motion]: 'reduce' },
    { [STORE.theme]: 'system', [STORE.contrast]: 'normal', [STORE.density]: 'compact' },
    { [STORE.theme]: 'nonsense' },
  ];
  // where the choice is: only in an older localStorage, in the cookie (another port), or in both and different
  const places: [string, (k: string, v: string) => void][] = [
    ['localStorage', (k, v) => localStorage.setItem(k, v)],
    ['cookie', (k, v) => { writePref(k, v); localStorage.removeItem(k); }],
    ['cookie over localStorage', (k, v) => { writePref(k, v); localStorage.setItem(k, v === 'light' ? 'dark' : 'light'); }],
  ];
  for (const [where, save] of places) {
    for (const saved of cases) {
      it(`sets what the app sets for ${JSON.stringify(saved)} in ${where}`, () => {
        for (const [k, v] of Object.entries(saved)) save(k, v);
        prePaint();
        const before = attrs();
        for (const n of Object.keys(before)) html().removeAttribute(n);
        fakeMedia(false);
        stop = appearance.init();
        expect(before).toEqual(attrs());
      });
    }
  }

  it('carries no colour: tokens.ts is the only source', () => {
    const js = readFileSync(join(process.cwd(), 'public/theme.js'), 'utf8').replace(/\/\/.*$/gm, '');
    expect(js).not.toMatch(/#[0-9a-f]{3,8}\b|rgb|oklch/i);
  });

  it('does nothing, and does not throw, when storage is blocked', () => {
    vi.stubGlobal('localStorage', { getItem() { throw new Error('blocked'); } });
    expect(prePaint).not.toThrow();
    expect(html().hasAttribute('data-theme')).toBe(false);
  });
});

describe('the focus ring', () => {
  const press = (key: string) => window.dispatchEvent(new KeyboardEvent('keydown', { key }));

  it('knows the pointer from the keyboard, so a clicked text field stays quiet', () => {
    stop = appearance.init();
    expect(html().dataset.focus).toBeUndefined();
    window.dispatchEvent(new Event('pointerdown'));
    expect(html().dataset.focus).toBe('pointer');
    press('a'); // typing in the clicked field does not bring the ring back
    expect(html().dataset.focus).toBe('pointer');
    press('Tab');
    expect(html().dataset.focus).toBeUndefined();
  });

  it('stops listening with the rest', () => {
    appearance.init()();
    window.dispatchEvent(new Event('pointerdown'));
    expect(html().dataset.focus).toBeUndefined();
  });
});
