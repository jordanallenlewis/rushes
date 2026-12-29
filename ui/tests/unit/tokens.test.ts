import { describe, expect, it } from 'vitest';
import { CONTRAST_PAIRS, CONTRASTS, HERE, HERE_ON_LIGHT, MODES, THEMES, TYPE, YOU, YOU_ON_LIGHT, contrast, cssVars, mix, oklch, palette, scale, tokensCss } from '../../src/lib/tokens';

// Pin the published studio and desktop colours, including the neutral scale computed by tokens.ts.
const PUBLISHED = {
  dark: { bg: '#0b0b0c', surface: '#121315', raised: '#18191c', hover: '#202225', line: '#26282b', lineStrong: '#67696c', faint: '#919296', muted: '#afb1b5', text: '#ededef', here: '#ffc300', you: '#6cc5ff', youText: '#6cc5ff', danger: '#f2716a' },
  light: { bg: '#f9fafb', surface: '#ffffff', raised: '#f4f5f7', hover: '#e8e9ee', line: '#dedfe4', lineStrong: '#85868a', faint: '#626367', muted: '#515256', text: '#151619', here: '#a07a00', you: '#0066a8', youText: '#0066a8', danger: '#b63132' },
} as const;

describe('design tokens', () => {
  for (const mode of MODES) {
    it(`${mode}: the generated palette is the published one`, () => {
      expect(THEMES[mode]).toMatchObject(PUBLISHED[mode]);
    });
    for (const level of CONTRASTS) {
      it(`${mode}, ${level} contrast: every contrast pair meets its WCAG minimum`, () => {
        const p = palette(mode, level);
        const value = (key: (typeof CONTRAST_PAIRS)[number][0]) => (key.startsWith('#') ? key : p[key as keyof typeof p]);
        const failures = CONTRAST_PAIRS.filter(([fg, bg, min]) => contrast(value(fg), p[bg]) < min).map(
          ([fg, bg, min]) => `${fg} on ${bg}: ${contrast(value(fg), p[bg]).toFixed(2)} < ${min}`,
        );
        expect(failures).toEqual([]);
      });
    }
    it(`${mode}: the primary button uses the text colour and status tints stay close to the surface`, () => {
      const p = THEMES[mode];
      expect(p.accent).toBe(p.text);
      for (const tint of [p.successTint, p.warningTint, p.dangerTint]) expect(contrast(tint, p.surface)).toBeLessThan(1.35);
    });
    it(`${mode}: higher contrast moves the hairline towards the text and makes tertiary text secondary`, () => {
      const [normal, more] = [palette(mode), palette(mode, 'more')];
      expect(contrast(more.line, more.surface)).toBeGreaterThan(contrast(normal.line, normal.surface));
      expect(more.faint).toBe(normal.muted);
      expect({ ...more, line: '', faint: '' }).toEqual({ ...normal, line: '', faint: '' });
    });
  }

  it('contrast is symmetric and black on white is 21', () => {
    expect(contrast('#000000', '#ffffff')).toBeCloseTo(21, 5);
    expect(contrast('#123456', '#abcdef')).toBeCloseTo(contrast('#abcdef', '#123456'), 10);
  });

  it('oklch converts to sRGB and clips to the gamut', () => {
    expect(oklch(0, 0)).toBe('#000000');
    expect(oklch(1, 0)).toBe('#ffffff');
    expect(oklch(0.7, 0.4, 25)).toMatch(/^#ff[0-9a-f]{4}$/);
  });

  it('a mix with a neutral keeps the other colour’s hue', () => {
    expect(mix([1, 0], [0.5, 0.11, 155], 0.14)[2]).toBeCloseTo(155, 6);
    expect(mix([0.2, 0.1, 350], [0.2, 0.1, 10], 0.5)[2]).toBeCloseTo(0, 6); // the short way round
  });

  it('themes share every variable name', () => {
    const names = MODES.flatMap((m) => CONTRASTS.map((c) => Object.keys(cssVars(m, c)).sort().join()));
    expect(new Set(names).size).toBe(1);
  });

  it('reserves colour for the playhead, personal choices and danger', () => {
    const names = Object.keys(cssVars('dark'));
    expect(names.filter((n) => /running|info|changed/.test(n))).toEqual([]);
    for (const mode of MODES) {
      expect(cssVars(mode)['--c-playhead']).toBe('var(--c-here)');
      expect(cssVars(mode)['--c-focus']).toBe('var(--c-you)');
      const p = THEMES[mode];
      expect([p.success, p.warning]).toEqual([p.text, p.text]);
      const grey = (hex: string) => { const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)); return Math.max(r, g, b) - Math.min(r, g, b) <= 8; };
      const hued = Object.entries(p).filter(([, hex]) => !grey(hex)).map(([name]) => name).sort();
      expect(hued).toEqual(['danger', 'dangerFill', 'dangerTint', 'here', 'you', 'youText']);
    }
  });

  it('uses darker blue and amber on light and checks every pane and hovered row', () => {
    expect(THEMES.dark).toMatchObject({ here: HERE, you: YOU, youText: YOU });
    expect(THEMES.light).toMatchObject({ here: HERE_ON_LIGHT, you: YOU_ON_LIGHT, youText: YOU_ON_LIGHT });
    for (const bg of ['bg', 'surface', 'raised', 'hover']) {
      expect(CONTRAST_PAIRS).toContainEqual(['youText', bg, 4.5]);
      expect(CONTRAST_PAIRS).toContainEqual(['you', bg, 3]);
      expect(CONTRAST_PAIRS).toContainEqual(['here', bg, 3]);
    }
  });

  it('exports the type ramp, one spacing scale, four heights and four radii', () => {
    const vars = cssVars('dark');
    expect(Object.values(TYPE).map((t) => `${t.size}/${t.line}`)).toEqual(['11/14', '12/16', '13/18', '15/20', '18/24', '22/28', '28/34']);
    expect(vars['--fs-micro']).toBe('11px');
    expect(vars['--fs-md']).toBe('13px');
    expect(vars['--lh-3xl']).toBe('34px');
    expect(scale.space).toEqual([2, 4, 6, 8, 12, 16, 20, 24, 32, 40, 48, 64]);
    expect(vars['--s-1']).toBe('2px');
    expect(vars['--s-12']).toBe('64px');
    expect(Object.keys(vars).filter((n) => /^--s-/.test(n))).toHaveLength(12);
    expect(Object.values(scale.height)).toEqual([24, 28, 32, 44]);
    expect(Object.values(scale.radius)).toEqual([3, 5, 8, 12]);
  });

  it('an exit is never longer than the enter', () => {
    const ms = (v: string) => Number(v.replace('ms', ''));
    expect(ms(scale.motion.exit)).toBeLessThan(ms(scale.motion.base));
    expect(scale.motion.base).toBe('180ms');
  });

  it('the stylesheet follows the system with no attribute, and each setting is one attribute', () => {
    const css = tokensCss();
    expect(css).toContain(`:root { color-scheme: dark;`);
    expect(css).toContain(`@media (prefers-color-scheme: light) { :root:not([data-theme]) { color-scheme: light;`);
    expect(css).toContain(`:root[data-theme='light'] { color-scheme: light;`);
    expect(css).toContain(`:root[data-contrast='more'] { --c-line: ${palette('dark', 'more').line}; --c-faint: ${THEMES.dark.muted}; }`);
    expect(css).toContain(`:root[data-density='comfortable'] { --fs-sm: 13px; --fs-md: 14px; --fs-lg: 16px; }`);
    expect(css).toContain(`--c-bg: ${THEMES.light.bg};`);
  });
});
