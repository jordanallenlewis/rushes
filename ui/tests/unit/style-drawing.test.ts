import { describe, expect, it } from 'vitest';
import { drawing, HIGH, WIDE } from '../../src/lib/styleDrawing';
import { brokenLink } from '../../src/lib/styleWords';
import { saySettings } from '../../src/lib/styleSettings';
import type { StyleFacts } from '../../src/lib/types';

const usual: StyleFacts = { 'cut.max_pause': 0.9, 'captions.burn': true, 'captions.size': 0.078, 'captions.position': 0.879, 'captions.max_chars': 32, 'captions.lines': 1, 'render.width': 1920, 'render.height': 1080 };
const text = (f: StyleFacts) => drawing({ ...usual, ...f }).captions?.lines.map((l) => l.words.map((w) => w.text).join(' '));

describe('a style without a sample, drawn from its settings', () => {
  it('has the letters, the shape and the pace of the style', () => {
    const c = drawing({ ...usual, 'brand_values.font': 'Archivo Black', 'brand_values.accent_color': '#ff7a1a', 'captions.bold': false, 'captions.box': 0.5, 'captions.style': 'highlight' }).captions!;
    expect(c).toMatchObject({ font: 'Archivo Black', weight: 400, accent: '#ff7a1a', back: 0.5 });
    expect(c.lines[0].words.filter((w) => w.lit)).toHaveLength(1);
    expect(text({ 'captions.case': 'upper', 'captions.max_chars': 12 })).toEqual(['START WITH']);
    expect(text({ 'captions.lines': 2, 'captions.max_chars': 16 })).toEqual(['Start with the', 'one thing you']);
    expect(text({ 'captions.show': 'word' })).toEqual(['thing']);
    expect(text({ 'captions.burn': false })).toBeUndefined(); expect(text({ 'captions.mode': 'off' })).toBeUndefined();
    const box = (w: number, h: number) => { const b = drawing({ 'render.width': w, 'render.height': h }).box; return b.w / b.h; };
    expect(box(1080, 1920)).toBeCloseTo(9 / 16); expect(box(1000, 1000)).toBeCloseTo(1); expect(box(2560, 1080)).toBeCloseTo(2560 / 1080);
    const pieces = (p: number) => drawing({ ...usual, 'cut.max_pause': p }).cuts.length;
    expect(pieces(0.25)).toBeGreaterThan(pieces(0.9)); expect(pieces(0.9)).toBeGreaterThan(pieces(1.6));
    expect(drawing({ 'cut.engine': 'none' }).cuts).toHaveLength(1);
  });
  it('stays inside its picture and holds real numbers, whatever the settings say', () => {
    const odd = [0, -5, 1e300, NaN, Infinity, '', 'x;}</style>', "a'b", true, false, 0.02, 400];
    for (const key of ['render.width', 'render.height', 'captions.size', 'captions.max_chars', 'captions.lines', 'captions.position', 'captions.outline', 'captions.box', 'cut.max_pause', 'cut.shot_max_s', 'brand_values.font', 'brand_values.accent_color', 'captions.highlight'])
      for (const v of odd) {
        const d = drawing({ ...usual, [key]: v });
        expect(JSON.stringify(d), `${key} ${v}`).not.toMatch(/null,"|NaN|<|'/);
        expect(d.box.x).toBeGreaterThanOrEqual(0); expect(d.box.x + d.box.w).toBeLessThanOrEqual(WIDE); expect(d.box.y + d.box.h).toBeLessThan(HIGH);
        expect(d.cuts.length).toBeLessThan(80); expect(d.cuts.every((c) => Number.isFinite(c.x) && c.w > 0 && c.x + c.w <= WIDE)).toBe(true);
        for (const l of d.captions?.lines ?? []) expect(l.w).toBeLessThanOrEqual(d.box.w);
      }
  });
});

describe('no setting is hidden', () => {
  const row = (key: string, value: unknown) => ({ key, label: '', about: '', value, usual: null });
  it('lists one side of the picture alone, a setting without any words, and a long value whole', () => {
    const long = { colours: Array.from({ length: 12 }, (_, i) => `#0000${i + 10}`) };
    const { groups, fine } = saySettings([row('render.width', 3840), row('odd.key', 1), row('graphics.params', long)]);
    expect(groups).toEqual([]);
    expect(fine.map((f) => f.what)).toEqual(['render.width', 'odd.key', 'graphics.params']);
    expect(fine[2].value).toBe(JSON.stringify(long));
  });
  it('says the light of a grade, and how long a card stays', () => {
    const { groups } = saySettings([row('picture.eq', 'contrast=1.2:brightness=-0.2'), row('graphics.title_card', { template: 'clean', hold: 9 })]);
    expect(groups.flatMap((g) => g.rows).map((r) => r.value)).toEqual(['more contrast, dimmed', 'yes, 9 s']);
    const said = (eq: string) => saySettings([row('picture.eq', eq)]).groups[0].rows[0].value;
    expect(said('contrast=1.1:gamma_r=1.4:gamma_b=1.4')).toContain('pinker'); expect(said('contrast=1.01:saturation=1.2')).toBe('stronger colours, small corrections');
    expect(said('contrast=1.2:gamma_g=1.4')).toBe('more contrast, greener'); expect(said('contrast=1.2:gamma_g=0.7:gamma_weight=0.5')).toBe('more contrast, pinker, gentler in bright parts');
  });
});

describe('a link that leads to no style', () => {
  it('is told from a good one, with the style it most likely means', () => {
    for (const good of ['paper-boat/quick-cuts', '@paper-boat', 'abc/x']) expect(brokenLink(good), good).toBeNull();
    for (const bad of ['', 'x', 'paper-boat', 'ab/x', 'paper-boat/', 'a--b/x', 'paper-boat/x/y', '@', '@A', 'paper-boat/<b>', `abc/${'a'.repeat(61)}`]) expect(brokenLink(bad)?.text, bad).toMatch(/\.$/);
    expect(brokenLink('Paper-Boat/Quick-Cuts).')?.maybe).toBe('paper-boat/quick-cuts');
    for (const near of ['paper-boat/quick-cuts?x=1', 'paper-boat/quick-cuts@3', '@paper-boat/quick-cuts']) expect(brokenLink(near)?.maybe, near).toBe('paper-boat/quick-cuts');
    for (const device of ['con/quick-cuts', 'paper-boat/aux', 'lpt1/com2']) expect(brokenLink(device), device).toMatchObject({ maybe: undefined });
    expect(brokenLink('paper-boat/quick%2')?.maybe).toBeUndefined();
    expect(brokenLink('x'.repeat(500))!.text.length).toBeLessThan(300);
  });
});
