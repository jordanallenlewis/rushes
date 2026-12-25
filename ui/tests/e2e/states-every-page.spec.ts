// Every page in every state, on a phone and on a desk: nothing sideways, nothing cut at the edge, no words of a
// program, and no page that claims what nobody has told it. RUSHES_SHOTS=<folder> keeps a picture of each.
import { expect, test, type Page } from '@playwright/test';
import { lay, LONG, type World } from './world';

const T = '#/take/sample-take/talking-head/';
const PROJECT = { run: `${T}run`, review: `${T}review`, outputs: `${T}outputs`, storyboard: `${T}storyboard` };
const PAGES = { home: '#/', new: '#/new', setup: '#/setup', settings: '#/settings', hardware: '#/hardware', profiles: '#/profiles', styles: '#/styles', ...PROJECT };
const ONE_WORD = 'Donaudampfschifffahrtselektrizitaetenhauptbetriebswerkbauunterbeamtengesellschaft and what the camera saw';
/** Said only by a server that has answered. */
const CLAIMS = /not started|nothing running|not available|does not list|not open yet|coming soon|no decisions yet|no output is selected|update rushes/i;

const faults = (page: Page) => page.evaluate(() => {
  const width = document.documentElement.clientWidth; const bad: string[] = [];
  if (document.documentElement.scrollWidth > width) bad.push(`the page is ${document.documentElement.scrollWidth} px wide`);
  const scrolls = (e: HTMLElement | null): boolean => !!e && e !== document.body && (/auto|scroll/.test(getComputedStyle(e).overflowX) || !!e.closest('.tl, .timeline') || scrolls(e.parentElement));
  for (const e of document.querySelectorAll<HTMLElement>('button, a, h1, h2, p, input, select, .state')) {
    if (!e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || e.closest('.sr-only, .sr')) continue;
    const r = e.getBoundingClientRect();
    if (r.width > 2 && r.height > 2 && r.right > width + 1 && !scrolls(e.parentElement)) bad.push(`cut at the edge: ${(e.textContent || e.ariaLabel || '').trim().slice(0, 50)}`);
  }
  const said = document.body.innerText.match(/.{0,30}(\bundefined\b|\bNaN\b|\[object|Traceback|site-packages|HTTP \d|\bnull\b).{0,30}/);
  if (said) bad.push(`words of a program: ${said[0]}`);
  for (const img of document.images) if (img.complete && !img.naturalWidth && img.checkVisibility({ opacityProperty: true, visibilityProperty: true })) bad.push(`a broken picture: ${img.alt || img.src.split('?')[0]}`);
  return bad;
});

async function look(page: Page, name: string, hash: string, w: World, late = false): Promise<void> {
  if (late) await page.goto(hash);
  if (late) await page.waitForLoadState('networkidle').catch(() => undefined);
  await lay(page, w);
  if (!late) await page.goto(hash);
  if (late) await expect(page.getByText('Rushes is not reachable.', { exact: true })).toBeVisible({ timeout: 15_000 });
  else if (w.answer === 'offline') await expect(page.getByRole('heading', { name: 'Rushes is not reachable' })).toBeVisible();
  else if (w.answer === 'error') await expect(page.getByRole('heading', { name: 'Rushes had a problem' })).toBeVisible();
  else if (w.answer === 'never') { await expect(page.getByText('Rushes is starting')).toBeVisible(); expect.soft(await faults(page), name).toEqual([]); await expect(page.locator('.app')).toBeVisible({ timeout: 6000 }); }
  else await page.waitForTimeout(500);
  if (process.env.RUSHES_SHOTS) await page.screenshot({ path: `${process.env.RUSHES_SHOTS}/${page.viewportSize()!.width}-${name}.png` });
  expect.soft(await faults(page), name).toEqual([]);
  if (w.answer && !late) expect.soft(await page.locator('body').innerText(), name).not.toMatch(CLAIMS);
}

for (const [width, height] of [[393, 852], [1440, 900]] as const) {
  test.describe(`${width} x ${height}`, () => {
    test.use({ viewport: { width, height }, hasTouch: width < 600, isMobile: width < 600 });
    const fresh = async (page: Page, each: [string, string, World, boolean?][]) => {
      test.setTimeout(120_000);
      for (const [name, hash, w, late] of each) {
        const next = await page.context().newPage();
        await look(next, name, hash, w, late);
        await next.close();
      }
    };
    for (const answer of ['never', 'offline', 'error'] as const) {
      test(`the server ${{ never: 'takes for ever', offline: 'is not there', error: 'answers with an error' }[answer]}`, async ({ page }) => {
        await fresh(page, Object.entries(PAGES).map(([n, h]) => [`${answer}-${n}`, h, { answer }]));
      });
    }
    test('the server goes away while a page is open', async ({ page }) => {
      await fresh(page, Object.entries({ home: '#/', run: PROJECT.run, outputs: PROJECT.outputs }).map(([n, h]) => [`lost-${n}`, h, { answer: 'offline' }, true]));
    });
    for (const end of ['done', 'checks', 'checks-no-video', 'internal', 'stage', 'cancelled', 'board', 'board-none', 'signoff', 'running'] as const) {
      test(`a run that ended like this: ${end}`, async ({ page }) => {
        await fresh(page, Object.entries({ home: '#/', ...PROJECT }).map(([n, h]) => [`${end}-${n}`, h, { end, board: true }]));
      });
    }
    test('names of 60 letters and of one endless word', async ({ page }) => {
      await fresh(page, [LONG, ONE_WORD].flatMap((name, i) => Object.entries({ home: '#/', ...PROJECT, settings: '#/settings' }).map(([n, h]): [string, string, World] => [`long${i}-${n}`, h, { end: 'checks', name, board: true }])));
    });
    test('200 projects in every state', async ({ page }) => {
      await fresh(page, [['many', '#/', { projects: 200 }], ['many-long', '#/', { projects: 200, name: ONE_WORD }], ['few', '#/', { projects: 7, name: LONG }]]);
      await lay(page, { projects: 200 });
      await page.goto('#/');
      await expect(page.locator('article[data-take]')).toHaveCount(200);
      await page.locator('[data-filter="review"]').click();
      await expect(page.locator('article[data-state="waiting"]')).toHaveCount(75);
      await expect(page.locator('article[data-state="checks"]')).toHaveCount(25);
    });
    test('an address of a project that is gone', async ({ page }) => {
      await look(page, 'gone', '#/take/not-there/talking-head/run', {});
      await expect(page.getByText('No project called not-there')).toBeVisible();
    });
    test('the page goes on by itself when the server is back', async ({ page }) => {
      await lay(page, { answer: 'offline' });
      await page.goto('#/hardware');
      await expect(page.getByRole('heading', { name: 'Rushes is not reachable' })).toBeVisible();
      await page.unrouteAll();
      await expect(page.getByText('Example GPU 16').first()).toBeVisible({ timeout: 10_000 });
      await expect(page.getByText('Rushes is not reachable')).toHaveCount(0);
    });
  });
}
