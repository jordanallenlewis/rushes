import { describe, expect, it } from 'vitest';
import { CONTRAST_PAIRS, STATUS_HUES, THEMES, contrast, cssVars, shadcnVars, type Palette } from '../../src/lib/tokens';

describe('design tokens', () => {
  for (const [name, p] of Object.entries(THEMES)) {
    it(`${name}: every contrast pair meets WCAG AA`, () => {
      const value = (key: (typeof CONTRAST_PAIRS)[number][0]) => key.startsWith('#') ? key : p[key as keyof typeof p];
      const failures = CONTRAST_PAIRS.filter(([fg, bg, min]) => contrast(value(fg), p[bg]) < min).map(
        ([fg, bg, min]) => `${fg} on ${bg}: ${contrast(value(fg), p[bg]).toFixed(2)} < ${min}`,
      );
      expect(failures).toEqual([]);
    });
  }

  it('contrast is symmetric and black on white is 21', () => {
    expect(contrast('#000000', '#ffffff')).toBeCloseTo(21, 5);
    expect(contrast('#123456', '#abcdef')).toBeCloseTo(contrast('#abcdef', '#123456'), 10);
  });

  it('themes share every variable name', () => {
    const names = Object.values(THEMES).map((p) => Object.keys(cssVars(p)).sort().join());
    expect(new Set(names).size).toBe(1);
  });
  it('exports the complete type and spacing scales', () => {
    const vars = cssVars(THEMES.studio);
    expect(vars['--fs-xs']).toBe('12px');
    expect(vars['--fs-3xl']).toBe('32px');
    expect(vars['--lh-xs']).toBe('16px');
    expect(vars['--lh-3xl']).toBe('40px');
    expect(vars['--s-8']).toBe('8px');
    expect(vars['--s-64']).toBe('64px');
  });

  it('black and white only: every token is a neutral grey except the status hues (red, amber)', () => {
    for (const [name, t] of Object.entries(THEMES)) {
      for (const [k, v] of Object.entries(t) as [keyof Palette, string][]) {
        if (STATUS_HUES.has(k)) continue;
        const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(v) ?? /^rgba\((\d+), (\d+), (\d+), [\d.]+\)$/.exec(v);
        expect(m, `${name}.${k} = ${v}`).not.toBeNull();
        const [r, g, b] = m!.slice(1, 4).map((x) => (x.length === 2 && /[a-f]/i.test(x) ? parseInt(x, 16) : v.startsWith('#') ? parseInt(x, 16) : Number(x)));
        expect(r === g && g === b, `${name}.${k} = ${v} is not a neutral grey`).toBe(true);
      }
    }
  });

  it('dark and light mirror each other: white primary on dark, black primary on light', () => {
    expect(THEMES.dark.accent.toLowerCase()).toBe('#fafafa');
    expect(THEMES.light.accent.toLowerCase()).toBe('#0a0a0a');
    expect(contrast(THEMES.dark.accentText, THEMES.dark.accent)).toBeGreaterThan(15);
    expect(contrast(THEMES.light.accentText, THEMES.light.accent)).toBeGreaterThan(15);
  });

  it('the component library reads the same palette', () => {
    const v = shadcnVars(THEMES.dark);
    expect(v['--primary']).toBe(THEMES.dark.accent);
    expect(v['--ring']).toBe(THEMES.dark.text);
    expect(v['--destructive']).toBe(THEMES.dark.bad);
  });
});
