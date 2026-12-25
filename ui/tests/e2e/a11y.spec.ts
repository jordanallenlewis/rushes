import { expect } from '@playwright/test';
import { ALLOWED, faults, paleIcons, report } from './a11y';
import { open, SCREENS, STATES } from './a11y-states';
import { ownServer as test } from './util';

// The accessibility scan of every page and state (a11y-states.ts), in dark and light, on a desk and on a phone. A fault
// of any impact fails, with the rule, the element and what is wrong with it. What a scan cannot see (the keyboard, large
// text, motion) is in a11y-people.spec.ts.

test.describe.configure({ mode: 'parallel' });

for (const [screen, viewport] of Object.entries(SCREENS)) {
  test.describe(screen, () => {
    test.use({ viewport, ...(screen === 'phone' ? { hasTouch: true, isMobile: true } : {}) });
    for (const state of STATES.filter((s) => !s.only || s.only === screen)) {
      test.describe(() => {
        if (state.flags) test.use({ serverFlags: state.flags });
        test(`${state.name}: no fault in dark and light`, async ({ page }) => {
          await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' }); // a colour half way is no colour of the page
          await open(page, state);
          const found: string[] = [];
          for (const colorScheme of ['dark', 'light'] as const) {
            await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
            const bad = await faults(page);
            if (bad.length) found.push(`${state.name}, ${screen}, ${colorScheme}\n\n${report(bad)}`);
            for (const pale of await paleIcons(page)) found.push(`${state.name}, ${screen}, ${colorScheme}: ${pale}`);
          }
          expect(found.join('\n\n'), 'accessibility faults').toBe('');
        });
      });
    }
  });
}

test('a page with a fault fails, and the report names the rule and the element', async ({ page }) => {
  await page.goto('#/');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
  expect(await faults(page)).toEqual([]);
  await page.evaluate(() => {
    const main = document.querySelector('main')!;
    main.insertAdjacentHTML('beforeend', '<button id="nameless"></button><p id="pale" style="color:#777;background:#888">Too pale to read</p>');
  });
  const said = report(await faults(page));
  expect(said).toContain('button-name (critical)');
  expect(said).toContain('#nameless');
  expect(said).toContain('<button id="nameless"></button>');
  expect(said).toContain('color-contrast (serious)');
  expect(said).toContain('#pale');
  await page.evaluate(() => document.querySelector('main')!.insertAdjacentHTML('beforeend', '<button aria-label="Faint" style="background:#888;color:#999"><svg width="16" height="16"><path fill="none" d="M2 8h12" stroke="currentColor" /></svg></button>'));
  expect(await paleIcons(page)).toEqual([expect.stringContaining('Faint')]);
});

test('every fault that is allowed to stay links to its issue', () => {
  for (const a of ALLOWED) expect(a.issue.split('/issues/')[1] ?? '', `${a.rule} at ${a.target}`).toMatch(/^[0-9]+$/);
  expect(ALLOWED.length).toBeLessThanOrEqual(5);
});
