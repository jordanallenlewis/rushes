// Every page in every state, on a phone and on a desk: nothing sideways, nothing cut at the edge, no words of a
// program, and no page that claims what nobody has told it. RUSHES_SHOTS=<folder> keeps a picture of each.
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { expect, test, type Page } from '@playwright/test';
import { lay, LONG, type World } from './world';

const T = '#/take/sample-take/talking-head/';
const PROJECT = { run: `${T}run`, review: `${T}review`, outputs: `${T}outputs`, storyboard: `${T}storyboard` };
const PAGES = { home: '#/', new: '#/new', setup: '#/setup', settings: '#/settings', hardware: '#/hardware', profiles: '#/profiles', styles: '#/styles', ...PROJECT };
const ONE_WORD = 'Donaudampfschifffahrtselektrizitaetenhauptbetriebswerkbauunterbeamtengesellschaft and what the camera saw';
/** Said only by a server that has answered. */
const CLAIMS = /not started|nothing running|not available|does not list|not open yet|coming soon|no decisions yet|no output is selected|update rushes|no decision here|\b0 kept|waveform appears|select an output/i;

const faults = (page: Page) => page.evaluate(() => {
  const width = document.documentElement.clientWidth; const bad: string[] = [];
  if (document.documentElement.scrollWidth > width) bad.push(`the page is ${document.documentElement.scrollWidth} px wide`);
  const scrolls = (e: HTMLElement | null): boolean => !!e && e !== document.body && (/auto|scroll/.test(getComputedStyle(e).overflowX) || !!e.closest('.tl, .timeline') || scrolls(e.parentElement));
  for (const e of document.querySelectorAll<HTMLElement>('button, a, h1, h2, p, input, select, .state')) {
    if (!e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || e.closest('.sr-only, .sr, .notice')) continue; // a notice slides in from the edge
    const r = e.getBoundingClientRect();
    if (r.width > 2 && r.height > 2 && r.right > width + 1 && !scrolls(e.parentElement)) bad.push(`cut at the edge: ${(e.textContent || e.ariaLabel || '').trim().slice(0, 50)}`);
  }
  // nothing lies over a control that is on the screen, and no control's words leave it. A notice may: it goes away. A phone's bar at the foot may: the list under it scrolls.
  const front = document.querySelector<HTMLElement>('dialog[open], [aria-modal="true"]') ?? document.body;
  for (const e of front.querySelectorAll<HTMLElement>('button, a.btn, select')) {
    if (!e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || e.closest('.notice, .tl, .timeline, [inert]')) continue;
    const r = e.getBoundingClientRect(); const name = (e.textContent || e.ariaLabel || '').trim().slice(0, 40);
    const x = r.x + r.width / 2, y = r.y + r.height / 2;
    let seen = r.width > 2 && r.height > 2 && x > 0 && y > 0 && x < innerWidth && y < innerHeight;
    for (let p = e.parentElement; p && seen; p = p.parentElement) {
      const c = getComputedStyle(p); if (c.overflowX === 'visible' && c.overflowY === 'visible') continue;
      const b = p.getBoundingClientRect(); if (x < b.left || x > b.right || y < b.top || y > b.bottom) seen = false;
    }
    if (!seen) continue;
    const top = document.elementFromPoint(x, y);
    if (top && !e.contains(top) && !top.contains(e) && !top.closest('.notice, .phone-bar')) bad.push(`covered: ${name} by ${top.className}`);
    const words = document.createRange(); words.selectNodeContents(e); const w = words.getBoundingClientRect();
    const cut = [...e.querySelectorAll('*'), e].some((n) => getComputedStyle(n).textOverflow === 'ellipsis' || getComputedStyle(n).overflowX !== 'visible');
    if (!cut && !e.matches('select') && w.width && (w.left < r.left - 2 || w.right > r.right + 2 || w.top < r.top - 2 || w.bottom > r.bottom + 2)) bad.push(`words leave their button: ${name}`);
  }
  const said = document.body.innerText.match(/.{0,30}(\bundefined\b|\bNaN\b|\[object|Traceback|site-packages|HTTP \d|\bnull\b).{0,30}/);
  if (said) bad.push(`words of a program: ${said[0]}`);
  for (const img of document.images) if (img.complete && !img.naturalWidth && img.checkVisibility({ opacityProperty: true, visibilityProperty: true })) bad.push(`a broken picture: ${img.alt || img.src.split('?')[0]}`);
  return bad;
});

/** Everything asked for has come, and each picture has loaded or has tried its last fallback, however busy the machine is.
 * One that stays broken is not waited for longer: `faults` names it. */
async function settled(page: Page): Promise<void> {
  await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => undefined); // a film can keep loading
  await page.waitForFunction(() => [...document.images].every((img) => {
    const r = img.getBoundingClientRect(); const near = r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth; // a lazy one further off waits
    return !img.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || (img.complete ? img.naturalWidth > 0 : !near);
  }), undefined, { timeout: 15_000 }).catch(() => undefined);
}

async function look(page: Page, name: string, hash: string, w: World, late = false): Promise<void> {
  if (late) await page.goto(hash);
  if (late) await page.waitForLoadState('networkidle').catch(() => undefined);
  await lay(page, w);
  if (!late) await page.goto(hash);
  if (late) await expect(page.locator('p.lost, .run-line').getByText('Connection to Rushes lost. Trying again…')).toBeVisible({ timeout: 15_000 });
  else if (w.answer === 'offline') await expect(page.getByRole('heading', { name: 'Rushes is not reachable' })).toBeVisible();
  else if (w.answer === 'error') await expect(page.getByRole('heading', { name: 'Rushes had a problem' })).toBeVisible();
  else if (w.answer === 'never') { await expect(page.locator('.app .toolbar').first()).toBeVisible({ timeout: 2000 }); expect.soft(await faults(page), name).toEqual([]); await expect(page.locator('p.lost')).toContainText('Connecting to Rushes…', { timeout: 6000 }); }
  if (!w.answer) await settled(page);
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
      await fresh(page, Object.entries(PAGES).filter(([n]) => n !== 'setup' && n !== 'storyboard').map(([n, h]) => [`lost-${n}`, h, { answer: 'offline' }, true]));
    });
    for (const end of ['done', 'checks', 'checks-no-video', 'internal', 'stage', 'cancelled', 'board', 'board-none', 'signoff', 'signed', 'running'] as const) {
      test(`a run that ended like this: ${end}`, async ({ page }) => {
        await fresh(page, Object.entries({ home: '#/', ...PROJECT }).map(([n, h]) => [`${end}-${n}`, h, { end, board: true }]));
      });
    }
    test('a project that never ran, and a storyboard that waits to be approved', async ({ page }) => {
      await fresh(page, Object.entries({ home: '#/', ...PROJECT }).map(([n, h]): [string, string, World] => [`fresh-${n}`, h, { fresh: true, board: true }]));
      await fresh(page, [['made-storyboard', PROJECT.storyboard, { end: 'board', board: 'made' }], ['made-long', PROJECT.storyboard, { end: 'board', board: 'made', name: ONE_WORD }]]);
      await lay(page, { fresh: true, board: true });
      await page.goto(PROJECT.run);
      await expect(page.getByRole('heading', { name: 'This project has not run yet' })).toBeVisible();
      await page.waitForTimeout(2500); // the status and the list have come, and come again
      await expect(page.getByRole('heading', { name: 'This project has not run yet' })).toBeVisible();
      await expect(page.getByText('Not started', { exact: true }).locator('visible=true').and(page.locator('h1'))).toHaveCount(0);
      await page.unrouteAll();
      await lay(page, { end: 'board', board: 'made' });
      await page.goto(PROJECT.storyboard);
      await page.reload();
      await expect(page.getByRole('button', { name: 'Approve and build' })).toBeVisible();
    });
    test('no project at all', async ({ browser }) => {
      const server = spawn(process.execPath, ['mock/server.mjs', '--port', '0', '--token', 'e2e', '--empty', '--ui', process.env.RUSHES_UI_DIST ?? 'dist'], { stdio: ['ignore', 'pipe', 'inherit'] });
      try {
        const line = await new Promise<string>((done) => createInterface({ input: server.stdout }).once('line', done));
        const context = await browser.newContext({ baseURL: (JSON.parse(line) as { url: string }).url, viewport: { width, height }, colorScheme: 'dark' });
        const page = await context.newPage();
        await page.goto('#/settings');
        await page.evaluate(() => localStorage.setItem('rushes.firstrun', '"shown"'));
        await fresh(page, Object.entries(PAGES).filter(([n]) => !(n in PROJECT)).map(([n, h]) => [`empty-${n}`, h, {}]));
        await page.goto('#/');
        await expect(page.getByRole('heading', { name: 'Drop footage to start a project' })).toBeVisible();
        await context.close();
      } finally { server.kill(); }
    });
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
    test('every open page reads again what it could not read, once the server is back', async ({ page }) => {
      test.setTimeout(120_000);
      const there: [string, RegExp][] = [['#/profiles', /One person to camera/], [PROJECT.review, /Welcome to this short sample take/], [PROJECT.outputs, /Thumbnails/], ['#/styles', /Calm talk/], [PROJECT.run, /Finished in/], ['#/settings/ai', /Local model/i], ['#/settings/models', /Text suggestions come from(?!Looking)/], ['#/styles/slow-river/calm-talk', /Calm talk/]];
      for (const [hash, words] of there) {
        const next = await page.context().newPage();
        await next.goto('#/settings');
        await expect(next.getByRole('heading', { name: 'General' })).toBeVisible();
        const lost: World = { answer: 'offline' };
        await lay(next, lost);
        await next.evaluate((h) => { location.hash = h; }, hash);
        await expect(next.locator('p.lost, .run-line[data-line="lost"]')).toContainText('Trying again…', { timeout: 15_000 });
        lost.over = true;
        await next.unrouteAll();
        await expect(next.locator('p.lost, .run-line[data-line="lost"]').getByText('Connection to Rushes lost')).toHaveCount(0, { timeout: 15_000 });
        await expect(next.locator('#app')).toContainText(words, { timeout: 15_000 });
        await expect(next.locator('main, .view').getByText(/could not (be )?(load|list)|is not (running|reachable)/i)).toHaveCount(0);
        await next.close();
      }
    });
    test('a question that is never answered does not stop the next one', async ({ page }) => {
      let n = 0; let answers = false;
      await page.route('**/api/contract', (r) => { n++; return answers ? r.continue() : undefined; });
      await page.goto('#/hardware');
      await expect(page.getByRole('heading', { name: 'Rushes is not reachable' })).toBeVisible({ timeout: 30_000 });
      await page.waitForTimeout(3200); // the next question is under way, without an answer
      const before = n;
      answers = true;
      await page.getByRole('button', { name: 'Try again' }).click();
      await expect(page.getByText('Example GPU 16').first()).toBeVisible();
      expect(n).toBeGreaterThan(before);
    });
    test('an address that is no longer valid says how to go on, not that Rushes is broken', async ({ page }) => {
      await page.route(/\/api\//, (r) => r.fulfill({ status: 401, json: { rushes_json: 1, command: 'x', ok: false, data: null, warnings: [], error: { kind: 'usage', message: 'missing or wrong token', fix: 'open the URL the server printed' } } }));
      await page.goto('#/');
      await expect(page.getByRole('heading', { name: 'This address is no longer valid' })).toBeVisible();
      await expect(page.getByText('Open Rushes again from the app')).toBeVisible();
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
