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

/** What is wrong on the page as it is now. Every impact counts, not only the serious and critical ones. */
export async function faults(page: Page): Promise<Fault[]> {
  const covered = await page.locator('.popover, [role="listbox"]').count() > 0;
  const { violations } = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  return violations
    .map((v) => ({
      rule: v.id, impact: v.impact ?? 'unknown', help: v.help, url: v.helpUrl,
      elements: v.nodes
        .map((n) => ({ target: n.target.flat().join(' '), html: n.html, why: [...n.any, ...n.all, ...n.none].map((c) => c.message).join('; ') }))
        // an open menu lies over the buttons under it, for as long as it is open: they are not small
        .filter((e) => !(covered && v.id === 'target-size' && e.why.includes('partially obscured')))
        .filter((e) => !ALLOWED.some((a) => a.rule === v.id && a.target === e.target)),
    }))
    .filter((v) => v.elements.length);
}

/** One fault per paragraph: the rule, then each element with its place, its tag and what is wrong with it. */
export function report(found: Fault[]): string {
  return found.map((f) => [`${f.rule} (${f.impact}): ${f.help}`, `  ${f.url}`, ...f.elements.flatMap((e) => [`  - ${e.target}`, `    ${e.html.replace(/\s+/g, ' ').slice(0, 220)}`, `    ${e.why}`])].join('\n')).join('\n\n');
}
