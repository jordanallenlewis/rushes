import { describe, expect, it } from 'vitest';
import { CONTRAST_PAIRS, CONTRASTS, GOLD, MODES, THEMES, TYPE, contrast, cssVars, mix, oklch, palette, scale, tokensCss } from '../../src/lib/tokens';

// The one Rushes palette (studio, desktop app, website, marketing). tokens.ts computes it; these are the published
// values it must come out as, so a change to the generator that moves a colour fails here.
const PUBLISHED = {
  dark: { bg: '#0b0c0f', surface: '#121315', raised: '#18191c', hover: '#202225', line: '#26282b', lineStrong: '#67696c', faint: '#919296', muted: '#afb1b5', text: '#ecedef', you: '#e3b341', youText: '#e3b341', danger: '#f2716a' },
  light: { bg: '#f9fafb', surface: '#ffffff', raised: '#f4f5f7', hover: '#e8e9ee', line: '#dedfe4', lineStrong: '#85868a', faint: '#626367', muted: '#515256', text: '#151619', you: '#a67c00', youText: '#8e6400', danger: '#b63132' },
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
    it(`${mode}: the accent is the text colour and tints are derived, not picked`, () => {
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

  it('has no blue "running" and no purple "info": the only hues are gold for you and red for what failed', () => {
    const names = Object.keys(cssVars('dark'));
    expect(names.filter((n) => /running|info|changed/.test(n))).toEqual([]);
    expect(cssVars('dark')['--c-playhead']).toBe('var(--c-text)');
    expect(cssVars('dark')['--c-focus']).toBe('var(--c-you)');
    for (const mode of MODES) {
      const p = THEMES[mode];
      expect([p.success, p.warning]).toEqual([p.text, p.text]);
      const grey = (hex: string) => { const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)); return Math.max(r, g, b) - Math.min(r, g, b) <= 8; };
      const hued = Object.entries(p).filter(([, hex]) => !grey(hex)).map(([name]) => name).sort();
      expect(hued).toEqual(['danger', 'dangerFill', 'dangerTint', 'you', 'youText']);
    }
  });

  it('gold is the star gold on dark, and a darker gold of the same hue on light', () => {
    expect(GOLD).toBe('#e3b341');
    expect(THEMES.dark.you).toBe(GOLD);
    expect(contrast(THEMES.light.you, THEMES.light.surface)).toBeGreaterThan(3);
    expect(contrast(GOLD, THEMES.light.surface)).toBeLessThan(3); // why the light theme has its own
  });

  it('what a scan cannot tell is readable too: the marks of the timeline, and words over a picture', () => {
    const rgb = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
    const over = (a: string, part: number, b: string) => `#${rgb(a).map((v, i) => Math.round(v * part + rgb(b)[i] * (1 - part)).toString(16).padStart(2, '0')).join('')}`;
    for (const mode of MODES) for (const c of CONTRASTS) {
      const p = palette(mode, c);
      // Timeline.svelte: .mark, .mark:hover, .mark.kept, .mark.kept:hover, .mark.rejected, .words i
      const pairs = { open: [p.text, over(p.faint, 0.4, p.raised)], 'open, pointed at': [p.text, over(p.text, 0.24, p.raised)], kept: [p.bg, over(p.text, 0.62, p.raised)], 'kept, pointed at': [p.bg, over(p.text, 0.76, p.raised)], rejected: [p.faint, p.raised], word: [p.muted, p.hover] };
      for (const [name, [fg, bg]] of Object.entries(pairs)) expect(contrast(fg, bg), `${mode}, ${c}: ${name}`).toBeGreaterThanOrEqual(4.5);
      // a switch: its track on the pane, and its knob on the track
      expect(contrast(p.lineStrong, p.raised), `${mode}, ${c}: switch`).toBeGreaterThanOrEqual(3);
      expect(contrast(p.bg, p.lineStrong), `${mode}, ${c}: knob`).toBeGreaterThanOrEqual(3);
    }
    // --c-on-media on --c-media-scrim, over the worst picture there is: white
    expect(contrast('#f5f5f5', over('#000000', 0.72, '#ffffff'))).toBeGreaterThanOrEqual(4.5);
  });

  it('exports the type ramp, one spacing scale, four heights and four radii', () => {
    const vars = cssVars('dark');
    expect(Object.values(TYPE).map((t) => `${t.size}/${t.line}`)).toEqual(['11/14', '12/16', '13/18', '15/20', '18/24', '22/28', '28/34']);
    // in rem: 11, 13 and 34 px at the browser's usual 16 px, and twice that for somebody who set 32
    expect(vars['--fs-micro']).toBe('0.6875rem');
    expect(vars['--fs-md']).toBe('0.8125rem');
    expect(vars['--lh-3xl']).toBe('2.125rem');
    expect(vars['--h-sm']).toBe('1.75rem');
    expect(vars['--h-touch']).toBe('max(44px, 2rem)');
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
    expect(css).toContain(`:root[data-density='comfortable'] { --fs-sm: 0.8125rem; --fs-md: 0.875rem; --fs-lg: 1rem; }`);
    expect(css).toContain(`--c-bg: ${THEMES.light.bg};`);
    // asked for in the system's settings, more contrast needs no setting here
    expect(css).toContain(`@media (prefers-contrast: more) { :root:not([data-contrast]) { --c-line: ${palette('dark', 'more').line};`);
  });
});
