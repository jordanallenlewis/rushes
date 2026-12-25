// The accessibility scan (#340). axe reads the page as a screen reader's rules do and names each rule that is broken.
import { AxeBuilder } from '@axe-core/playwright';
import type { Page } from '@playwright/test';

export interface Fault { rule: string; impact: string; help: string; url: string; elements: { target: string; html: string; why: string }[] }

/**
 * Faults that stay for now, each with the issue it is worked on in: `{ rule: 'color-contrast', target: '.thing',
 * issue: 'https://github.com/jordanallenlewis/rushes/issues/…' }`. Keep it short: a fault that is quick to repair is
 * repaired instead.
 */
export const ALLOWED: { rule: string; target: string; issue: string }[] = [];

/** WCAG 2.0 to 2.2, levels A and AA, and what axe calls best practice (landmarks, headings and their order). */
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa', 'best-practice'];

/**
 * Of buttons that are too small because something lies over them: which are so only under an open menu or list. They are
 * not small, and free again as soon as it closes. What lies over them has to be the menu, not another button.
 */
const underMenu = (page: Page, small: { at: string; over: string[] }[]): Promise<boolean[]> => page.evaluate((small) => small.map(({ at, over }) => {
  const menus = over.map((q) => document.querySelector(q)?.closest('.popover, [role="listbox"]'));
  return menus.length > 0 && menus.every((m) => m && !m.contains(document.querySelector(at)));
}), small);

/** What is wrong on the page as it is now. Every impact counts, not only the serious and critical ones. */
export async function faults(page: Page): Promise<Fault[]> {
  const { violations } = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const path = (target: unknown[]) => target.flat().join(' ');
  const small = violations.filter((v) => v.id === 'target-size').flatMap((v) => v.nodes).map((n) => ({ at: path(n.target), over: n.any.flatMap((c) => (c.message.includes('partially obscured') ? c.relatedNodes ?? [] : [])).map((r) => path(r.target)) }));
  const covered = await underMenu(page, small);
  const excused = new Set(small.filter((_, i) => covered[i]).map((s) => s.at));
  return violations
    .map((v) => ({
      rule: v.id, impact: v.impact ?? 'unknown', help: v.help, url: v.helpUrl,
      elements: v.nodes
        .map((n) => ({ target: path(n.target), html: n.html, why: [...n.any, ...n.all, ...n.none].map((c) => c.message).join('; ') }))
        .filter((e) => !(v.id === 'target-size' && excused.has(e.target)))
        .filter((e) => !ALLOWED.some((a) => a.rule === v.id && a.target === e.target)),
    }))
    .filter((v) => v.elements.length);
}

/** Buttons that are only a picture and too pale to see: 3 to 1 against what is behind them (WCAG 1.4.11). axe reads text only. */
export const paleIcons = (page: Page): Promise<string[]> => page.evaluate(() => {
  const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!;
  type C = [number, number, number, number];
  const rgba = (c: string): C => { canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = c; canvas.fillRect(0, 0, 1, 1); const d = canvas.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const over = (a: C, b: C): C => [0, 1, 2].map((i) => a[i] * a[3] + b[i] * (1 - a[3])).concat(1) as C;
  const light = (c: C) => { const [r, g, b] = c.slice(0, 3).map((v) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4)); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const out = new Set<string>();
  for (const el of document.querySelectorAll<HTMLElement>('button, a[href], summary, [role="button"], [role="slider"]')) {
    const svg = el.querySelector('svg');
    if (!svg || el.innerText.trim() || el.matches(':disabled, [aria-disabled="true"]') || !el.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
    const box = svg.getBoundingClientRect();
    if (!box.width || document.elementsFromPoint(box.x + box.width / 2, box.y + box.height / 2).some((e) => e.matches('img, video, canvas'))) continue; // on a picture: no one colour
    // the colours behind it, from the icon out to the first that lets nothing through, and how much of the icon is left
    const behind: C[] = [];
    let seen = 1;
    for (let p: Element | null = svg; p; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (!behind.some((c) => c[3] === 1)) behind.push(rgba(cs.backgroundColor));
      seen *= Number(cs.opacity);
    }
    const ground = behind.reduceRight<C>((under, c) => over(c, under), [255, 255, 255, 1]);
    const best = Math.max(...[...svg.querySelectorAll('*')].flatMap((s) => { const cs = getComputedStyle(s); return [cs.stroke, cs.fill].filter((c) => c !== 'none'); }).map((c) => {
      const ink = rgba(c); ink[3] *= seen;
      const [a, b] = [light(over(ink, ground)), light(ground)].sort((p, q) => q - p);
      return (a + 0.05) / (b + 0.05);
    }));
    if (best < 3) out.add(`pale icon (${best.toFixed(1)}:1): ${el.getAttribute('aria-label') ?? el.title}`);
  }
  return [...out];
});

/** One fault per paragraph: the rule, then each element with its place, its tag and what is wrong with it. */
export function report(found: Fault[]): string {
  return found.map((f) => [`${f.rule} (${f.impact}): ${f.help}`, `  ${f.url}`, ...f.elements.flatMap((e) => [`  - ${e.target}`, `    ${e.html.replace(/\s+/g, ' ').slice(0, 220)}`, `    ${e.why}`])].join('\n')).join('\n\n');
}
