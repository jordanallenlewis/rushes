import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { THEMES, type Palette } from '../../src/lib/tokens';

// The desktop app's start page (desktop/shell) shows before the studio does, in the same window: it has to be painted
// with the studio's colours, or the window changes colour when the studio takes over. The page is plain CSS with no
// build, so its values are typed in; tokens.ts computes the real ones, and this keeps the two the same.
const css = readFileSync(join(process.cwd(), '../desktop/shell/boot.css'), 'utf8');
const blocks = [...css.matchAll(/:root \{(.*?)\}/gs)].map((m) => Object.fromEntries([...m[1].matchAll(/--(\w+): (#[0-9a-f]{6});/g)].map((v) => [v[1], v[2]])));

describe('the desktop start page', () => {
  it('has a dark block and a light block', () => {
    expect(blocks).toHaveLength(2);
    expect(css).toMatch(/@media \(prefers-color-scheme: light\) \{\s*:root \{/);
  });
  (['dark', 'light'] as const).forEach((mode, i) => {
    it(`${mode}: every colour is the studio's`, () => {
      const used = blocks[i];
      expect(Object.keys(used)).toHaveLength(9);
      const studio = THEMES[mode] as unknown as Record<string, string>;
      expect(used).toEqual(Object.fromEntries(Object.keys(used).map((k) => [k, studio[k as keyof Palette]])));
    });
  });
});
