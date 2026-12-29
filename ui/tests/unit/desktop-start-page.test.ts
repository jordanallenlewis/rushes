import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { THEMES, type Palette } from '../../src/lib/tokens';

// The desktop app's start page (desktop/shell) shows before the studio does, in the same window: it has to be painted
// with the studio's colours, or the window changes colour when the studio takes over. The page is plain CSS with no
// build, so its values are typed in; tokens.ts computes the real ones, and this keeps the two the same.
const shell = join(process.cwd(), '../desktop/shell');
const css = readFileSync(join(process.cwd(), '../desktop/shell/boot.css'), 'utf8');
/** Each block of colours by its selector: the system's dark, the system's light, and the studio's Light chosen. */
const blocks = Object.fromEntries(
  [...css.matchAll(/(:root[^{]*) \{([^}]*--bg[^}]*)\}/g)].map((m) => [m[1], Object.fromEntries([...m[2].matchAll(/--(\w+): (#[0-9a-f]{6});/g)].map((v) => [v[1], v[2]]))]),
);
const SELECTORS = { dark: ':root', light: ":root:not([data-theme='dark'])", chosenLight: ":root[data-theme='light']" } as const;

describe('the desktop start page', () => {
  it('has a dark block, a light one for the system and a light one for the studio', () => {
    expect(Object.keys(blocks).sort()).toEqual(Object.values(SELECTORS).sort());
    expect(css).toMatch(/@media \(prefers-color-scheme: light\) \{\s*:root:not\(\[data-theme='dark'\]\) \{/);
  });
  (['dark', 'light', 'chosenLight'] as const).forEach((which) => {
    it(`${which}: every colour is the studio's`, () => {
      const used = blocks[SELECTORS[which]];
      expect(Object.keys(used)).toHaveLength(10);
      const studio = THEMES[which === 'dark' ? 'dark' : 'light'] as unknown as Record<string, string>;
      expect(used).toEqual(Object.fromEntries(Object.keys(used).map((k) => [k, studio[k as keyof Palette]])));
    });
  });
});

// #725: the studio's theme, which the app reads from the studio's cookie, decides the start page's, not the system's.
describe("the start page follows the studio's theme", () => {
  const html = readFileSync(join(shell, 'index.html'), 'utf8');
  const screen = (theme: string) => ({ title: 'Opening Rushes', detail: '', command: null, log: [] as string[], done: 0, total: 0, busy: true, buttons: [], tick: null, theme });
  let answer = screen('system');
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    document.documentElement.removeAttribute('data-theme');
  });
  async function start() {
    vi.useFakeTimers();
    document.body.innerHTML = html.slice(html.indexOf('<body>') + 6, html.indexOf('<script'));
    vi.stubGlobal('__TAURI_INTERNALS__', { invoke: async (command: string) => (command === 'boot_state' ? answer : null) });
    new Function(readFileSync(join(shell, 'boot.js'), 'utf8'))();
    await vi.advanceTimersByTimeAsync(0);
  }
  const theme = () => document.documentElement.getAttribute('data-theme');

  it('Light chosen in the studio is light here on a dark system, and Dark is dark on a light one', async () => {
    answer = screen('light');
    await start();
    expect(theme()).toBe('light');
    answer = screen('dark');
    await vi.advanceTimersByTimeAsync(300);
    expect(theme()).toBe('dark');
  });
  it('reports completed steps and keeps package output folded until a failure', async () => {
    answer = { ...screen('dark'), done: 1, total: 3, log: ['a package'] };
    await start();
    const bar = document.querySelector('[role=progressbar]')!;
    const details = document.querySelector('details')!;
    expect(bar.getAttribute('aria-valuenow')).toBe('1');
    expect(bar.getAttribute('aria-valuemax')).toBe('3');
    expect(details.open).toBe(false);
    details.open = true;
    answer.log.push('another');
    await vi.advanceTimersByTimeAsync(300);
    expect(details.open).toBe(true);
    details.open = false;
    answer.busy = false;
    await vi.advanceTimersByTimeAsync(300);
    expect(details.open).toBe(true);
    answer = screen('dark');
    await vi.advanceTimersByTimeAsync(300);
    expect(details.open).toBe(false);
    expect(bar.hasAttribute('aria-valuenow')).toBe(false);
  });
  it('System leaves it to the system', async () => {
    answer = screen('light');
    await start();
    answer = screen('system');
    await vi.advanceTimersByTimeAsync(300);
    expect(theme()).toBeNull();
  });
});
