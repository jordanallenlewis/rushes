import { expect, test, type Locator, type Page } from '@playwright/test';

// Shared tastes (#826, #827): a mock of its own, since these change who is signed in and which profiles there are.
const Q = 'paper-boat/quick-cuts';
const set = (page: Page, b: Record<string, unknown>) => page.request.post('/__mock/hub', { data: b, headers: { Authorization: 'Bearer e2e' } }).then((r) => expect(r.ok()).toBe(true));
const list = (page: Page) => page.getByTestId('style-list');
const tile = (page: Page, id: string) => page.locator(`[data-style="${id}"]`);
test.beforeEach(async ({ page }) => { await set(page, { reset: true }); });

test('from Profiles to a style that moves, by mouse and by keyboard, and nothing loads before', async ({ page }) => {
  const asked: string[] = []; page.on('request', (r) => asked.push(r.url()));
  await page.goto('#/profiles');
  await page.getByRole('link', { name: 'Browse tastes' }).press('Enter'); // no pointer, or it may rest on a tile
  await expect(page.getByRole('heading', { level: 1, name: 'Browse tastes' })).toBeVisible();
  await expect(tile(page, Q)).toContainText('Fast cuts, big captions, lively zooms, no music');
  await expect(tile(page, Q).locator('img')).toBeVisible();
  expect(asked.filter((u) => u.includes('clip.mp4'))).toEqual([]);
  await tile(page, Q).hover();
  await expect(tile(page, Q).locator('video.running')).toBeVisible();
  await tile(page, 'slow-river/calm-talk').getByRole('link').focus();
  await page.keyboard.press('Tab');
  await page.keyboard.press('Shift+Tab');
  await expect(page.locator('video')).toHaveCount(1);
  await page.mouse.move(2, 2);
  await expect(tile(page, Q).locator('video')).toHaveCount(0);
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { level: 1, name: 'Calm talk' })).toBeVisible();
  expect(asked.filter((u) => !u.startsWith(new URL(page.url()).origin) && !u.startsWith('blob:') && !u.startsWith('data:'))).toEqual([]);
});

test('with less motion a sample plays only when asked', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('#/styles');
  await tile(page, Q).hover();
  await page.waitForTimeout(500);
  await expect(page.locator('video')).toHaveCount(0);
  await tile(page, Q).getByRole('button', { name: 'Play the sample of Quick cuts' }).click();
  await expect(tile(page, Q).locator('video')).toHaveCount(1);
  await tile(page, Q).getByRole('button', { name: 'Stop the sample of Quick cuts' }).click();
  await expect(page.locator('video')).toHaveCount(0);
});

test('search, kind and pace; nothing found; going back finds the list as it was', async ({ page }) => {
  await page.goto('#/styles');
  await page.getByRole('radio', { name: 'Shorts' }).check();
  await expect(list(page).getByRole('link')).toHaveText(['Tall and bold', 'Small window']);
  await page.getByRole('radio', { name: 'Any video' }).check();
  await page.getByLabel('Pace').selectOption('Slow');
  await expect(list(page).getByRole('link')).toHaveText(['Calm talk', 'Wide and quiet']);
  await list(page).getByRole('link', { name: 'Calm talk' }).click();
  await page.getByRole('link', { name: 'All tastes' }).click();
  await expect(list(page).getByRole('link')).toHaveText(['Calm talk', 'Wide and quiet']);
  await page.getByRole('searchbox').fill('zebra');
  await expect(page.getByRole('heading', { name: 'No taste fits' })).toBeVisible();
  await page.getByRole('button', { name: 'Show all tastes' }).click();
  await expect(tile(page, Q)).toBeVisible();
});

test('500 styles come a page at a time', async ({ page }) => {
  await set(page, { state: 'many' });
  await page.goto('#/styles');
  const tiles = page.locator('main .tile'); const shelved = page.locator('[data-shelf] .tile');
  await expect(tiles.first()).toBeVisible();
  const ids = () => tiles.evaluateAll((all) => all.map((e) => (e as HTMLElement).dataset.style));
  // the list has 24 and then 48; what stands on a shelf is not there a second time
  await expect(shelved).toHaveCount(16); await expect(list(page).locator('.tile')).toHaveCount(20);
  await page.getByRole('button', { name: 'Show more' }).click();
  await expect(list(page).locator('.tile')).toHaveCount(44);
  const all = await ids(); expect(new Set(all).size, 'a style stands in one place').toBe(all.length);
  await page.getByLabel('Order').selectOption('Newest'); // sorted, it is one list
  await expect(list(page).locator('.tile')).toHaveCount(24); await expect(shelved).toHaveCount(0);
});

for (const [state, title] of [['closed', 'Shared tastes are not open yet'], ['nothing', 'The site cannot be reached'], ['empty', 'Share the first taste'], ['off', 'Shared tastes are switched off']] as const)
  test(`the state "${state}" says what is going on`, async ({ page }) => {
    await set(page, { state });
    await page.goto('#/styles');
    await expect(page.getByRole('heading', { name: title })).toBeVisible();
    if (state === 'off') { await page.getByRole('button', { name: 'Switch on' }).click(); await expect(tile(page, Q)).toBeVisible(); }
  });

test('with nothing shared the page asks for the first style, and has nothing to search', async ({ page }) => {
  await set(page, { state: 'empty' });
  await page.goto('#/styles');
  const first = page.getByTestId('first-style');
  await expect(first).toContainText('Nobody has shared one here yet');
  await expect(page.getByRole('searchbox')).toHaveCount(0);
  await expect(page.getByRole('group', { name: 'Kind of video' })).toHaveCount(0);
  await first.getByRole('link', { name: 'Open your tastes' }).click();
  await expect(page).toHaveURL(/#\/profiles$/);
});

test('with a few styles the last place asks for one more, but not in a search', async ({ page }) => {
  await set(page, { state: 'one' });
  await page.goto('#/styles');
  await expect(list(page).locator('.tile')).toHaveCount(1);
  const more = list(page).getByRole('link', { name: /Share one of yours/ });
  await expect(more).toHaveAttribute('href', '#/profiles');
  await page.getByRole('searchbox').fill('quick');
  await expect(more).toHaveCount(0);
  await expect(list(page).locator('.tile')).toHaveCount(1);
});

test('a person without styles: yours says how, another says so', async ({ page }) => {
  await set(page, { handle: 'morning-light' });
  await page.goto('#/styles/@morning-light');
  await expect(page.getByRole('heading', { name: 'You share no taste yet' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Open your tastes' })).toBeVisible();
  await page.goto('#/styles/@nobody-here');
  await expect(page.getByRole('heading', { name: 'nobody-here shares no taste right now' })).toBeVisible();
});

test('a style that cannot be checked is not taken, and the dialog keeps the keyboard', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Get taste' }).click();
  await set(page, { deny: ['bad_signature', 0] });
  const box = page.getByRole('dialog');
  await box.getByRole('button', { name: 'Make a copy' }).click();
  await expect(box).toContainText('Rushes only takes tastes whose list it can verify');
  // The button was disabled while it asked, so the focus is on nothing: Tab and Escape are still the dialog's.
  await page.keyboard.press('Tab');
  expect(await box.evaluate((e) => e.contains(document.activeElement))).toBe(true);
  await page.evaluate(() => (document.activeElement as HTMLElement).blur());
  await page.keyboard.press('Escape');
  await expect(box).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Get taste' })).toBeVisible();
});

test('signed out, rating, commenting, reporting and sharing ask to sign in, and go on afterwards', async ({ page }) => {
  await set(page, { own: 'my-show', used: { [Q]: 1 } });
  await page.goto(`#/styles/${Q}`);
  const box = page.getByRole('region', { name: 'Sign in' });
  for (const name of ['Rate it', 'Write a comment']) {
    await page.getByRole('button', { name }).click();
    await expect(box.first()).toBeVisible();
    await page.getByRole('button', { name: 'Not now' }).click();
    await expect(box).toHaveCount(0);
  }
  await page.getByRole('button', { name: 'Report this taste' }).click();
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Sign in' })).toBeVisible();
  await page.keyboard.press('Escape');
  await page.goto('#/profiles/my-show/share');
  await box.getByRole('button', { name: 'Sign in' }).click();
  await box.getByRole('button', { name: 'Use another device' }).click();
  await page.getByRole('link', { name: 'styles.example/hub/device' }).focus();
  await set(page, { confirm: 'morning-light' });
  await page.getByRole('button', { name: 'Yes, this is me' }).click();
  await expect(page.getByRole('textbox', { name: 'Name' })).toBeFocused(); // the keyboard goes on where the sign-in was
});

test('without the site: the copy with its date, and yours still works', async ({ page }) => {
  await set(page, { state: 'down', have: ['fast', Q, 2] });
  await page.goto('#/styles');
  await expect(page.getByTestId('copy-of')).toContainText('19 December 2026');
  await tile(page, 'slow-river/calm-talk').getByRole('link').click();
  await expect(page.getByTestId('copy-of')).toContainText('You can try and use this taste when the site answers again');
  await expect(page.getByRole('button', { name: 'Get taste' })).toHaveCount(0);
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByTestId('copy-of')).toContainText('Yours keeps working');
});

test('a site that is full, busy or resting says so, and when to try again', async ({ page }) => {
  await set(page, { state: 'resting' });
  await page.goto('#/styles');
  await expect(page.getByTestId('copy-of')).toContainText('The site has answered enough for today. This is the copy of 19 December 2026');
  await set(page, { reset: true, handle: 'morning-light' });
  await set(page, { handle: 'morning-light' });
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Write a comment' }).click();
  await page.getByLabel('Your comment').fill('Thank you');
  await set(page, { deny: ['hub_full', 7000] });
  await page.getByRole('button', { name: 'Comment', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('The site is full. Nothing was stored there. Try again in 2 hours.');
  await expect(page.getByLabel('Your comment')).toHaveValue('Thank you');
});

test('signing out when the site cannot be told says so, with the way to end it there', async ({ page }) => {
  await set(page, { handle: 'morning-light', untold: true });
  await page.goto('#/styles');
  await page.getByRole('button', { name: /^More: sign in/ }).click();
  await page.getByRole('menuitem', { name: 'Sign out morning-light' }).click();
  await expect(page.getByTestId('untold')).toContainText('styles.example could not be told yet');
  await expect(page.getByRole('link', { name: 'Open account' })).toHaveAttribute('href', 'https://styles.example/account#apps');
});

test('a picture that cannot be shown leaves the drawing, and nothing looks broken', async ({ page }) => {
  await page.route('**/poster.jpg*', (r) => r.fulfill({ status: 502, body: '' }));
  await page.goto('#/styles');
  await expect(tile(page, Q).locator('.media svg').first()).toBeVisible();
  await expect(tile(page, Q).locator('img')).toHaveCount(0);
});

test('withdrawn and blocked styles', async ({ page }) => {
  await set(page, { withdraw: Q, have: ['fast', Q, 2] });
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByRole('heading', { name: 'This taste is not shared any more' })).toBeVisible();
  await expect(page.getByText('You have it as fast, version 2. It keeps working.')).toBeVisible();
  await set(page, { reset: true, block: Q, have: ['fast', Q, 2] });
  await set(page, { block: Q, have: ['fast', Q, 2] });
  await page.reload();
  await expect(page.getByText('The people who run the site took it down.')).toBeVisible();
  await page.getByRole('button', { name: 'Remove fast' }).click();
  await page.getByRole('button', { name: 'Remove', exact: true }).click();
  await expect(page.getByText('You have it as')).toHaveCount(0);
});

test('a style for a new project: found, got and picked there', async ({ page }) => {
  await page.goto('#/new/sample-take');
  await page.getByRole('radio', { name: /^Vlog/ }).check();
  await page.getByRole('link', { name: 'Browse tastes' }).click();
  await expect(page.getByText('For your project Welcome to the sample take.')).toBeVisible();
  await tile(page, Q).getByRole('link').click();
  await expect(page.getByText('For your project Welcome to the sample take')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Try this taste' })).toBeVisible();
  await expect(page.getByLabel('compared with').locator('option:checked')).toHaveText('Vlog, chosen now');
  await page.getByRole('button', { name: 'Get taste' }).click();
  const dialog = page.getByRole('dialog', { name: 'Get Quick cuts' });
  const name = dialog.getByLabel('Name on this computer');
  await expect(name).toBeFocused();
  await expect(dialog).toContainText('Your project: ');
  await name.fill('talking-head');
  await expect(dialog.getByRole('button', { name: 'Use it for this project' })).toBeDisabled();
  await name.fill('My fast one');
  await name.press('Enter'); // the main button
  await expect(page).toHaveURL(/#\/new\/sample-take$/);
  await expect(page.getByRole('radio', { name: /My Fast One/ })).toBeChecked();
});

test('only adding a style leaves you on its page, and it can be used later', async ({ page }) => {
  await page.goto('#/new/sample-take');
  await page.getByRole('link', { name: 'Browse tastes' }).click();
  await tile(page, Q).getByRole('link').click();
  await page.getByRole('button', { name: 'Get taste' }).click();
  await page.getByRole('button', { name: 'Only add it' }).click();
  await expect(page.getByTestId('style-yours')).toContainText('You have it as quick-cuts, version 3.');
  await page.getByRole('button', { name: 'Use it for this project' }).click();
  await expect(page.getByRole('radio', { name: /Quick Cuts/ })).toBeChecked();
});

const wrote = (page: Page) => { const seen: string[] = []; page.on('request', (r) => { if (r.method() !== 'GET') seen.push(new URL(r.url()).pathname); }); return seen; };

test('try it on the start of the open project: at once, without touching it, then use it or not', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run'); // the project that is open
  await expect(page.locator('.crumb')).toContainText('Welcome');
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByTestId('for-project')).toContainText('Your project: Welcome to the sample take');
  const seen = wrote(page);
  for (const use of [false, true]) {
    await page.getByRole('button', { name: 'Try this taste' }).click();
    await expect(page.getByTestId('try')).toContainText('The first 30 seconds of Welcome to the sample take in this taste');
    await expect(page.getByTestId('try')).toBeFocused();
    await expect(page.getByTestId('try-video')).toBeVisible({ timeout: 20_000 });
    await page.getByRole('button', { name: 'The sample' }).click();
    await expect(page.getByTestId('try-video')).toHaveCount(0);
    await page.getByRole('button', { name: 'Your video' }).click();
    await expect(page.getByTestId('try-video')).toBeVisible();
    if (use) {
      await page.getByRole('button', { name: 'Get taste' }).click();
      await page.getByRole('dialog').getByRole('button', { name: 'Use it for this project' }).click();
      await expect(page).toHaveURL(/#\/new\/sample-take$/);
      await expect(page.getByRole('radio', { name: /Quick Cuts/ })).toBeChecked();
    } else {
      await page.getByRole('button', { name: 'Not for me' }).click();
      await expect(page.getByTestId('try-video')).toHaveCount(0);
      await expect(page.getByRole('button', { name: 'Try this taste' })).toBeFocused();
    }
  }
  // trying wrote nothing; what the person took at the end is kept with the project, and is all that is
  await expect.poll(() => seen.filter((p) => p.startsWith('/api/takes'))).toEqual(['/api/takes/sample-take/start']);
});

test('without an open project somebody chooses one; a look can be stopped, and one that fails says why', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Try this taste' }).click();
  const which = page.getByLabel('On which project?');
  await expect(which).toBeFocused();
  await which.selectOption({ label: 'Welcome to the sample take' });
  await page.getByRole('button', { name: 'Try it', exact: true }).click();
  await expect(page.getByTestId('try')).toHaveAttribute('data-state', 'running');
  const gone = page.waitForRequest((r) => /\/api\/hub\/looks\/[^/]+\/stop$/.test(r.url()));
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  await gone;
  await expect(page.getByTestId('try')).toHaveCount(0);
  await set(page, { fail: true });
  await page.getByRole('button', { name: 'Try this taste' }).click();
  await page.getByRole('button', { name: 'Try it', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('No words were found in the start of the recording.', { timeout: 20_000 });
  await set(page, { fail: false });
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(page.getByTestId('try-video')).toBeVisible({ timeout: 20_000 });
});

test('a look goes on when somebody leaves the page or loads it again', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Try this taste' }).click();
  await page.getByRole('button', { name: 'Try it', exact: true }).click();
  await expect(page.getByTestId('try')).toBeVisible();
  await page.goto('#/styles');
  await tile(page, 'slow-river/calm-talk').getByRole('link').click();
  await expect(page.getByRole('heading', { name: 'What it does' })).toBeVisible();
  await expect(page.getByTestId('try')).toHaveCount(0); // it is not of this style
  await page.goto(`#/styles/${Q}`);
  await page.reload();
  await expect(page.getByTestId('try-video')).toBeVisible({ timeout: 20_000 });
});

test('the page says what was measured, which versions there are, and what the style does in plain words', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByTestId('measured')).toHaveText('Measured on the sample: 20 cuts a minute, 2.9 words in a caption');
  const does = page.getByRole('region', { name: 'What it does' });
  await expect(does).toContainText('Caption look');
  await expect(does).toContainText('the spoken word stands out');
  const changes = page.getByRole('region', { name: 'What it changes' }).locator('dl.rows > div');
  await page.getByLabel('compared with').selectOption({ label: 'Talking head' });
  await expect(changes.filter({ hasText: 'Pauses' })).toHaveText(/Pauses\s*up to 0.9 s becomes up to 0.25 s/);
  await page.getByLabel('compared with').selectOption({ label: 'Vlog' });
  await expect(changes.filter({ hasText: 'Pauses' })).toHaveText(/Pauses\s*up to 1.1 s becomes up to 0.25 s/);
  await expect(page.getByRole('region', { name: 'Ratings' }).locator('.sums > div')).toHaveText([/Does well\s*Pace, Captions/, /Could be better\s*Camera moves/]);
  await page.getByText('Older versions').click();
  await expect(page.getByText(/^Version 2, /)).toBeVisible();
  await expect(page.getByText(/^Version 1, /)).toBeVisible();
});

test('all its settings, in words first and the finer ones by name', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await page.getByText('All 10 settings of this taste').click();
  const all = page.getByTestId('all-settings');
  for (const said of ['Pace', 'Captions', 'Colour and light', 'a little more contrast, a little stronger colours', 'Main colour', '#FFD75E', 'Finer points', 'Pauses in the speech shorter than this keep the music ducked']) await expect(all).toContainText(said);
  await expect(all).not.toContainText(/contrast=|picture\.eq|captions\./);
});

test('videos made with it open on a click, and nothing of them loads before', async ({ page, context }) => {
  const asked: string[] = []; page.on('request', (r) => asked.push(r.url()));
  await context.route('https://video.example.org/**', (r) => r.fulfill({ body: 'a video' }));
  await page.goto(`#/styles/${Q}`);
  const link = page.getByRole('link', { name: /Five kitchen tools/ });
  await expect(link).toContainText('opens video.example.org');
  await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  await page.waitForTimeout(400);
  expect(asked.filter((u) => u.includes('example.org'))).toEqual([]);
  const [other] = await Promise.all([context.waitForEvent('page'), link.click()]);
  await expect(other).toHaveURL('https://video.example.org/watch/five-tools');
});

test('where people watch it: a filter of its own, and it joins the others', async ({ page }) => {
  await page.goto('#/styles');
  await page.getByLabel('Watched on').selectOption('Phone, upright');
  await expect(list(page).getByRole('link')).toHaveText(['Tall and bold', 'Small window']);
  await page.getByLabel('Watched on').selectOption('Computer and TV');
  await page.getByLabel('Pace').selectOption('Slow');
  await expect(list(page).getByRole('link')).toHaveText(['Calm talk', 'Wide and quiet']);
  await page.getByLabel('Watched on').selectOption('Square');
  await expect(page.getByRole('heading', { name: 'No taste fits' })).toBeVisible();
  await page.getByRole('button', { name: 'Show all tastes' }).click();
  await expect(page.getByLabel('Watched on')).toHaveValue('');
});

test('save a style from the list and from its page; the list is there without the site', async ({ page }) => {
  await page.goto('#/styles');
  await tile(page, Q).getByRole('button', { name: 'Save Quick cuts' }).focus();
  await page.keyboard.press('Enter');
  await expect(tile(page, Q).getByRole('button', { name: 'Save Quick cuts' })).toHaveAttribute('aria-pressed', 'true');
  await tile(page, 'slow-river/calm-talk').getByRole('link').click();
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Saved', exact: true })).toBeVisible();
  await set(page, { state: 'nothing' });
  await page.goto('#/styles');
  await page.getByRole('link', { name: /^Saved/ }).click();
  await expect(page).toHaveURL(/#\/styles\/saved$/);
  await expect(list(page).getByRole('link')).toHaveText(['Calm talk', 'Quick cuts']);
  await page.reload();
  await expect(list(page).getByRole('link')).toHaveText(['Calm talk', 'Quick cuts']);
  await tile(page, Q).getByRole('button', { name: 'Save Quick cuts' }).click({ force: true });
  await expect(list(page).getByRole('link')).toHaveText(['Calm talk']);
  await tile(page, 'slow-river/calm-talk').getByRole('button', { name: 'Save Calm talk' }).click({ force: true });
  await expect(page.getByRole('heading', { name: 'Nothing saved yet' })).toBeVisible();
});

test('a saved style that is gone can be taken out', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Saved', exact: true })).toBeVisible();
  await set(page, { withdraw: Q });
  await page.reload();
  await page.getByRole('button', { name: 'Take it out' }).click();
  await expect(page.getByText('It is among your saved tastes.')).toHaveCount(0);
});

test('a link of a style opens its page and nothing else', async ({ page }) => {
  await page.goto('#/styles');
  await expect(tile(page, Q)).toBeVisible();
  const seen = wrote(page);
  for (const link of [`rushes://style/${Q}`, `https://styles.example/styles/${Q}?ref=1`]) {
    await page.goto('#/styles');
    await page.getByRole('searchbox').fill(link);
    await expect(page.getByRole('heading', { level: 1, name: 'Quick cuts' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'What it changes' })).toBeVisible();
  }
  await page.waitForTimeout(600);
  expect(seen.filter((p) => /^\/api\/(hub|profiles|takes|runs)/.test(p) && !p.endsWith('/compare'))).toEqual([]); // comparing reads; it stores nothing (test_serve_hub.py)
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.goto('#/styles');
  await page.getByRole('searchbox').fill(`https://elsewhere.example/styles/${Q}`);
  await expect(page.getByRole('heading', { name: 'No taste fits' })).toBeVisible();
});

test('rate it after using it: before that the page says so, and the kind of video goes with it', async ({ page }) => {
  await set(page, { handle: 'morning-light' });
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByTestId('rate-when')).toHaveText('You can rate it once you have tried or used it.');
  await expect(page.getByRole('button', { name: 'Rate it' })).toHaveCount(0);
  await set(page, { used: { [Q]: 3 } });
  await page.reload();
  await expect(page.getByTestId('rate-when')).toHaveText('You finished 3 videos with it. Others would like to know how it went.');
  for (const [stars, kind, said] of [['5 of 5', 'Screen recording', 'used for a screen recording'], ['2 of 5', 'Shorts', 'used for a short']]) {
    await page.getByRole('button', { name: /^(Rate it|Change your rating)$/ }).click();
    await page.getByRole('radio', { name: stars }).check();
    await page.getByRole('radio', { name: kind }).check();
    await page.getByRole('button', { name: 'Publish my rating' }).click();
    await expect(page.getByRole('region', { name: 'Ratings' })).toContainText(said);
  }
  // one rating a person: the second took the place of the first
  await expect(page.getByRole('region', { name: 'Ratings' }).getByText('morning-light', { exact: true })).toHaveCount(1);
  await expect(page.getByRole('region', { name: 'Ratings' })).not.toContainText('screen recording');
});

test('a quick look is use enough to rate it', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByRole('button', { name: 'Rate it' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Try this taste' }).click();
  await page.getByRole('button', { name: 'Try it', exact: true }).click();
  await expect(page.getByTestId('try-video')).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole('button', { name: 'Rate it' })).toBeVisible();
  // and the project it was tried on is the one it is used for
  await page.getByRole('button', { name: 'Get taste' }).click();
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Use it for this project' })).toBeVisible();
});

test('a site that keeps no kind of video is not asked to', async ({ page }) => {
  await set(page, { handle: 'morning-light', used: { [Q]: 1 }, takes: { rating_kind: false } });
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Rate it' }).click();
  await expect(page.getByRole('radio', { name: '4 of 5' })).toBeVisible();
  await expect(page.getByText('What did you use it for?')).toHaveCount(0);
});

test('while the site is open for reading only, nothing offers to write, and reporting works', async ({ page }) => {
  await set(page, { handle: 'morning-light', used: { [Q]: 1 }, takes: { writing: false } });
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByTestId('reading-only')).toBeVisible();
  await expect(page.locator('#st-comments')).toBeVisible();
  await expect(page.getByText('Does it also work when two people talk at once?')).toBeVisible();
  for (const name of ['Rate it', 'Write a comment', /^Reply to/]) await expect(page.getByRole('button', { name })).toHaveCount(0);
  await page.getByRole('button', { name: 'Report the comment of kitchen-table' }).click();
  await page.getByLabel('What is wrong?').selectOption('spam');
  const sent = page.waitForResponse((x) => /\/report$/.test(x.url()) && x.ok());
  await page.getByRole('dialog').getByRole('button', { name: 'Report' }).click();
  await sent;
  await expect(page.getByText('Reported. A person will look at it.').first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Get taste' })).toBeEnabled();
});

test('a report button on every style, rating and comment of somebody else', async ({ page }) => {
  await set(page, { handle: 'lantern' });
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByRole('button', { name: 'Report this taste' })).toBeVisible();
  for (const who of ['slow-river', 'kitchen-table']) await expect(page.getByRole('button', { name: `Report the rating of ${who}` })).toBeVisible();
  for (const who of ['kitchen-table', 'paper-boat', 'north-room']) await expect(page.getByRole('button', { name: `Report the comment of ${who}` })).toBeVisible();
  await expect(page.getByRole('button', { name: /Report the .* of lantern/ })).toHaveCount(0);
  await page.getByRole('button', { name: 'Report this taste' }).click();
  await page.getByLabel('What is wrong?').selectOption('impersonation');
  await page.getByRole('dialog').getByRole('button', { name: 'Report' }).click();
  await expect(page.getByText('Reported. A person will look at it.').first()).toBeVisible();
});

test('an author changes what people read, and links videos', async ({ page }) => {
  await set(page, { handle: 'slow-river' });
  await page.goto('#/styles/slow-river/calm-talk');
  await page.getByRole('button', { name: 'Change the text' }).click();
  const box = page.getByRole('dialog', { name: 'What people read' });
  await expect(box.getByLabel('Good for')).toBeFocused();
  await box.getByLabel('Good for').fill('Long evenings.');
  await box.getByRole('button', { name: 'Add a video' }).click();
  await expect(box.getByLabel('Address of video 1')).toBeFocused();
  await box.getByLabel('Address of video 1').fill('file:///etc/passwd');
  await box.getByLabel('Title of video 1').fill('A walk by the river');
  await box.getByRole('button', { name: 'Publish the text' }).click();
  await expect(box.getByRole('alert')).toContainText('not the public address of a video');
  await box.getByLabel('Address of video 1').fill('https://video.example.org/watch/river');
  await box.getByRole('button', { name: 'Publish the text' }).click();
  await expect(box).toHaveCount(0);
  await expect(page.getByText('Long evenings.')).toBeVisible();
  await expect(page.getByRole('link', { name: /A walk by the river/ })).toHaveAttribute('href', 'https://video.example.org/watch/river');
});

test('by keyboard alone: find, look at, save, try and use a style', async ({ page }) => {
  await page.goto('#/styles');
  await page.getByRole('searchbox').focus();
  await page.keyboard.type('quick');
  await expect(list(page).locator('.tile')).toHaveCount(1);
  const at = () => page.evaluate(() => (document.activeElement?.getAttribute('aria-label') ?? document.activeElement?.textContent ?? '').trim());
  const to = async (name: string) => { for (let n = 0; n < 60 && (await at()) !== name; n++) await page.keyboard.press('Tab'); expect(await at()).toBe(name); };
  await to('Quick cuts'); await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { level: 1, name: 'Quick cuts' })).toBeVisible();
  await page.evaluate(() => (document.activeElement as HTMLElement)?.blur());
  await to('Save'); await page.keyboard.press('Space'); await expect(page.getByRole('button', { name: 'Saved', exact: true })).toBeFocused();
  await to('Try this taste'); await page.keyboard.press('Enter');
  await expect(page.getByLabel('On which project?')).toBeFocused();
  await to('Try it'); await page.keyboard.press('Enter');
  await expect(page.getByTestId('try-video')).toBeVisible({ timeout: 20_000 });
  await page.evaluate(() => (document.activeElement as HTMLElement)?.blur());
  await to('Get taste'); await page.keyboard.press('Enter');
  await expect(page.getByLabel('Name on this computer')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Get taste' })).toBeFocused();
});

test('an update shows what it changes, keeps your changes, and one click goes back', async ({ page }) => {
  await set(page, { have: ['fast', Q, 2] });
  const asked: string[] = []; page.on('request', (r) => { if (/\/api\/hub\/./.test(r.url())) asked.push(r.url()); });
  const taken: string[] = []; page.on('request', (r) => { if (/\/update$/.test(r.url()) && r.postDataJSON()?.yes) taken.push(r.url()); });
  await page.goto('#/profiles/fast');
  await expect(page.getByRole('link', { name: 'Its shared taste' })).toBeVisible();
  await page.waitForTimeout(500);
  expect(asked, 'opening Profiles asks the site nothing (SECURITY.md)').toEqual([]);
  await page.getByRole('button', { name: 'Check for updates' }).click();
  await page.getByRole('link', { name: 'See the update' }).click();
  const yours = page.getByTestId('style-yours');
  await expect(yours).toContainText('What version 3 changes');
  await expect(yours.locator('dl.rows > div')).toHaveText([/Caption place\s*at the bottom becomes in the lower part/]);
  expect(taken, 'nothing is taken before the click').toEqual([]);
  await expect(yours).not.toContainText('yours stays'); // what does not change is no change
  await expect(yours).toContainText('Your own changes stay: Caption size.');
  await yours.getByRole('button', { name: 'Update fast' }).click();
  await expect.poll(() => taken.length).toBe(1);
  await expect(yours).toContainText('version 3');
  await yours.getByRole('button', { name: 'Back to version 2' }).click();
  await expect(yours).toContainText('You have it as fast, version 2.');
});

test('sign in with a code, rate, comment, answer and report; other people\'s words stay words', async ({ page, context }) => {
  await set(page, { used: { [Q]: 1 } });
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByText('<b>Works well</b> for me')).toBeVisible();
  await page.getByRole('button', { name: 'Rate it' }).click();
  await page.getByRole('region', { name: 'Sign in' }).getByRole('button', { name: 'Sign in', exact: true }).click();
  await page.getByRole('button', { name: 'Use another device' }).click();
  await expect(page.getByTestId('signin-code')).toHaveText('BCDF-GHJK');
  const link = page.getByRole('link', { name: 'styles.example/hub/device' });
  await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(link).toHaveAttribute('target', '_blank');
  await set(page, { confirm: 'morning-light' });
  await page.getByRole('button', { name: 'Yes, this is me' }).click();
  await expect(page.getByRole('form', { name: 'Your rating' })).toBeVisible();
  await page.getByRole('radio', { name: '4 of 5' }).check();
  await page.getByText('Rate single parts').click();
  await page.getByRole('radio', { name: '5 of 5' }).check();
  await page.getByRole('group', { name: 'Captions' }).getByRole('button', { name: 'Good' }).click();
  await page.getByLabel('What does it do well? (optional)').fill('Easy to follow');
  await page.getByLabel('What could be better? (optional)').fill('The captions hide the lower third');
  await page.getByRole('button', { name: 'Publish my rating' }).click();
  await expect(page.getByText('Easy to follow')).toBeVisible();
  await expect(page.getByText('Could be better: The captions hide the lower third')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Change your rating' })).toBeVisible();
  await page.getByRole('button', { name: 'Write a comment' }).click();
  await page.getByLabel('Your comment').fill('see https://example.org');
  await page.getByRole('button', { name: 'Comment', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Take the address out.');
  await page.getByLabel('Your comment').fill('Thank you for this');
  await page.getByRole('button', { name: 'Comment', exact: true }).click();
  await expect(page.getByText('Thank you for this')).toBeVisible();
  await page.getByRole('button', { name: 'Reply to north-room' }).click();
  await page.getByLabel('Your answer to north-room').fill('Same for me');
  await page.getByRole('button', { name: 'Reply', exact: true }).last().click();
  await expect(page.getByText('Same for me')).toBeVisible();
  await page.getByRole('button', { name: 'Report the comment of kitchen-table' }).click();
  await page.getByLabel('What is wrong?').selectOption('spam');
  await page.getByRole('dialog').getByRole('button', { name: 'Report' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expect(context.pages()).toHaveLength(1);
});

test('nobody rates their own style, and the author is marked', async ({ page }) => {
  await set(page, { handle: 'paper-boat' });
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByText('This is your taste. Others rate it')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Rate it' })).toHaveCount(0);
  await expect(page.getByText('Author', { exact: true })).toHaveCount(1);
});

test('share a style: all of it is shown, the name is typed, and it can be withdrawn', async ({ page }) => {
  await set(page, { handle: 'morning-light', own: 'my-show' });
  await page.goto('#/profiles/my-show');
  await page.getByRole('link', { name: 'Share taste' }).click();
  await expect(page.getByRole('heading', { name: 'What becomes public' })).toBeVisible();
  await expect(page.getByText('Words you look for can be private')).toBeVisible();
  const exact = page.getByRole('region', { name: 'What becomes public' });
  await expect(exact).toContainText('My own style');
  const rows = (of: Locator) => of.locator('dl > div').evaluateAll((all) => all.map((d) => [...d.children].map((x) => x.textContent?.trim()).join(': ')));
  expect(await rows(exact)).toEqual(['By: morning-light', 'Name: my-show', 'Description: My own styleFrom your taste. Change it there.', 'Pauses: up to 0.35 s', 'Caption size: big', 'Caption look: the spoken word stands out', 'Audio: duck hold: 0.4']); // one without plain words too
  expect(await rows(page.locator('section', { has: page.getByRole('heading', { name: 'What stays with you' }) }))).toEqual(['Words you look for can be private: scan.words', 'A file on your computer: sound.music_file', 'The AI service you use: llm.model']);
  await page.getByText('Show the exact files').click();
  await expect(page.getByTestId('publish-lock')).toContainText('hardware.where.matte');
  await expect(page.getByTestId('publish-file')).toContainText('id = "morning-light/my-show"');
  const button = page.getByRole('button', { name: 'Publish', exact: true });
  await expect(button).toBeDisabled();
  await page.getByLabel('Good for (optional)').fill('Cooking at home');
  await expect(exact).toContainText('Cooking at home');
  await page.getByTestId('publish-confirm').fill('my-show');
  await expect(button).toBeDisabled();
  await page.getByTestId('publish-confirm').fill('morning-light/my-show');
  await button.click();
  await page.getByRole('link', { name: 'See its page' }).click();
  await expect(page.getByText('Cooking at home')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Share a new version' })).toBeVisible();
  // Profiles knows it, and a new version starts from what the page says
  await page.goto('#/profiles/my-show');
  await expect(page.locator('[data-profile="my-show"]')).toContainText('Public');
  await page.getByRole('link', { name: 'Its public page' }).click();
  await page.getByRole('link', { name: 'Share a new version' }).click();
  await expect(page.getByLabel('Good for (optional)')).toHaveValue('Cooking at home');
  await expect(page.getByRole('button', { name: 'Publish version 2' })).toBeDisabled();
  await page.goto('#/styles/morning-light/my-show');
  await page.getByRole('button', { name: 'Withdraw' }).click();
  await page.getByRole('alertdialog').or(page.getByRole('dialog')).getByRole('button', { name: 'Withdraw' }).click();
  await expect(list(page)).toBeVisible();
  await expect(tile(page, 'morning-light/my-show')).toHaveCount(0);
});

test('a refused style says why, beside the button, until something is changed', async ({ page }) => {
  await set(page, { handle: 'morning-light', own: 'my-show' });
  await page.goto('#/profiles/my-show/share');
  await page.getByTestId('publish-confirm').fill('morning-light/my-show');
  await page.route('**/publish*', async (r) => { if (r.request().postDataJSON()?.confirm) await r.fulfill({ status: 400, json: { rushes_json: 1, command: 'profile publish', ok: false, data: { code: 'refused', problems: [{ code: 'text', key: 'good_for', text: 'Take the name out.' }] }, error: { kind: 'usage', message: 'no', stage: null, file: null, fix: '' }, warnings: [] } }); else await r.fallback(); });
  await page.getByRole('button', { name: 'Publish', exact: true }).click();
  await expect(page.getByTestId('publish-refused')).toHaveText('Not published.Take the name out.');
  await page.waitForTimeout(800);
  await expect(page.getByTestId('publish-refused')).toBeVisible();
  await page.getByLabel('Good for (optional)').fill('Cooking');
  await expect(page.getByTestId('publish-refused')).toHaveCount(0);
});

test('on a phone: targets of 44 px, nothing wider than the screen, in both themes', async ({ browser, baseURL }) => {
  for (const colorScheme of ['dark', 'light'] as const) {
    const c = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, colorScheme, baseURL });
    const page = await c.newPage();
    await set(page, { reset: true }); await set(page, { have: ['fast', Q, 2], own: 'my-show', handle: 'morning-light' });
    await page.goto('');
    for (const [to, ready] of [['#/styles', '[data-testid=style-list]'], [`#/styles/${Q}`, '#st-comments'], ['#/styles/the-long-winded-person-of-it/a-name-that-somebody-really-did-type-out-in-full-for-a-style', '.rows'], ['#/styles/saved', '.empty'], ['#/profiles/my-show/share', '[data-testid=publish-confirm]']]) {
      await page.goto(to); await page.waitForSelector(ready);
      const wrong = await page.evaluate(() => {
        const main = document.querySelector('main')!; const out = main.scrollWidth > main.clientWidth ? [`${main.scrollWidth - main.clientWidth}px too wide`] : [];
        for (const el of main.querySelectorAll('button, select, input:not([type=radio]), a.btn, summary, fieldset label')) { const r = el.getBoundingClientRect(); if (r.width && (r.height < 43.5 || r.width < 43.5)) out.push(`${Math.round(r.width)}x${Math.round(r.height)} ${el.textContent?.trim().slice(0, 30)}`); }
        for (const el of main.querySelectorAll('.btn')) if (el.scrollWidth > el.clientWidth + 1) out.push(`text out of its button: ${el.textContent?.trim()}`);
        return out;
      });
      expect(wrong, to).toEqual([]);
    }
    await c.close();
  }
});

test('under the serve CSP: no violation with pictures and a playing sample', async ({ page }) => {
  await page.addInitScript(() => { const w = window as unknown as { __csp: string[] }; w.__csp = []; document.addEventListener('securitypolicyviolation', (e) => w.__csp.push(`${e.violatedDirective} ${e.blockedURI}`)); });
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Play the sample of Quick cuts' }).click();
  await expect(page.locator('video.running')).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { __csp: string[] }).__csp)).toEqual([]);
});

test('while new styles have to wait, sharing says so before a name is typed, and goes on afterwards', async ({ page }) => {
  await set(page, { handle: 'morning-light', own: 'my-show', deny: ['publishing_rests', 3600] });
  await page.goto('#/profiles/my-show/share');
  await expect(page.getByRole('heading', { name: 'New tastes have to wait a little' })).toBeVisible();
  await expect(page.getByText('Nothing was published, and everything else works. Publish again in 60 minutes.')).toBeVisible();
  await expect(page.getByTestId('publish-confirm')).toHaveCount(0);
  await set(page, { deny: null });
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(page.getByTestId('publish-confirm')).toBeVisible();
});

test('who may not write is sent to the reason, not told to change what they wrote', async ({ page }) => {
  await set(page, { handle: 'morning-light', refuse: ['muted', 0] });
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Write a comment' }).click();
  await page.getByLabel('Your comment').fill('Thank you for this');
  await page.getByRole('button', { name: 'Comment', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('You cannot add anything there right now. The reason is on your account page. Finding and getting tastes still works.');
  await expect(page.getByRole('link', { name: 'Open account' })).toHaveAttribute('href', 'https://styles.example/account#shared');
  await expect(page.getByLabel('Your comment')).toHaveValue('Thank you for this');
});

test('when the site takes in no more today, what was written stays, and reading goes on', async ({ page }) => {
  await set(page, { handle: 'morning-light', own: 'my-show', refuse: ['busy', 30000], used: { [Q]: 1 } });
  const said = 'The site takes in no more today. Nothing was stored there. Finding and getting tastes still works. Try again tomorrow.';
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Write a comment' }).click();
  await page.getByLabel('Your comment').fill('Thank you for this');
  await page.getByRole('button', { name: 'Comment', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText(said);
  await expect(page.getByLabel('Your comment')).toHaveValue('Thank you for this');
  await page.getByRole('button', { name: 'Rate it' }).click();
  await page.getByRole('radio', { name: '4 of 5' }).check();
  await page.getByLabel('What does it do well? (optional)').fill('Easy to follow');
  await page.getByRole('button', { name: 'Publish my rating' }).click();
  await expect(page.getByRole('form', { name: 'Your rating' })).toContainText(said);
  await expect(page.getByLabel('What does it do well? (optional)')).toHaveValue('Easy to follow');
  await page.goto('#/profiles/my-show/share');
  await page.getByLabel('Good for (optional)').fill('Cooking at home');
  await page.getByTestId('publish-confirm').fill('morning-light/my-show');
  await page.getByRole('button', { name: 'Publish', exact: true }).click();
  await expect(page.getByTestId('publish-refused')).toContainText(said);
  await expect(page.getByLabel('Good for (optional)')).toHaveValue('Cooking at home');
  await expect(page.getByTestId('publish-confirm')).toHaveValue('morning-light/my-show');
  await page.goto('#/styles');
  await expect(tile(page, Q)).toBeVisible();
});

test('an old list of blocked tastes is said on the list, on a style and on the page of a person', async ({ page }) => {
  await page.goto('#/styles');
  await expect(tile(page, Q)).toBeVisible();
  await expect(page.getByTestId('list-old')).toHaveCount(0);
  await set(page, { old: '2026-12-10T08:00:00Z' });
  for (const [to, ready] of [['#/profiles', 'main'], ['#/styles', '[data-testid=style-list]'], [`#/styles/${Q}`, '#st-comments'], ['#/styles/@paper-boat', '[data-testid=style-list]']]) {
    await page.goto(to); if (to === '#/styles') await page.reload();
    await page.waitForSelector(ready);
    if (to !== '#/profiles') await expect(page.getByTestId('list-old')).toHaveText('The list of blocked tastes is from 10 December 2026, and no newer one came. A taste that was blocked since then may still be shown here.');
  }
});

test('by keyboard alone: use a style, rate it, report, update and share, and always see where you are', async ({ page }) => {
  await set(page, { handle: 'morning-light', own: 'my-show', have: ['fast', Q, 2], used: { [Q]: 1 } });
  const seen = () => page.evaluate(() => {
    const e = document.activeElement as HTMLElement; const drawn = (x: Element | null, p?: string) => { if (!x) return false; const c = getComputedStyle(x, p); return c.outlineStyle !== 'none' && parseFloat(c.outlineWidth) >= 1; };
    return { name: (e.getAttribute('aria-label') ?? (e as HTMLInputElement).labels?.[0]?.textContent ?? e.textContent ?? '').trim(), ring: drawn(e) || drawn(e, '::after') || drawn(e.closest('label')) };
  });
  const to = async (name: string | RegExp, key = 'Tab') => {
    const fits = (n: string) => (typeof name === 'string' ? n === name : name.test(n));
    for (let n = 0; n < 90 && !fits((await seen()).name); n++) await page.keyboard.press(key);
    const now = await seen(); expect(fits(now.name), `${name}, not ${now.name}`).toBe(true); expect(now.ring, `${now.name} shows where the keyboard is`).toBe(true);
  };
  await page.goto(`#/styles/${Q}`);
  await expect(page.locator('#st-comments')).toBeVisible();
  await to(/see what changes$/); await page.keyboard.press('Enter');
  await expect(page.getByTestId('style-yours')).toContainText('What version 3 changes');
  await to('Update fast'); await page.keyboard.press('Enter');
  await expect(page.getByTestId('style-yours')).toContainText('You have it as fast, version 3.');
  await to('Rate it', 'Shift+Tab'); await page.keyboard.press('Enter');
  await expect(page.getByRole('radio', { name: '1 of 5' })).toBeFocused();
  await page.keyboard.press('ArrowRight'); await page.keyboard.press('ArrowRight');
  await expect(page.getByRole('radio', { name: '3 of 5' })).toBeChecked();
  await to('Publish my rating'); await page.keyboard.press('Enter');
  await expect(page.getByRole('button', { name: 'Change your rating' })).toBeVisible();
  await to('Report the comment of north-room'); await page.keyboard.press('Enter');
  await expect(page.getByLabel('What is wrong?')).toBeFocused();
  await page.keyboard.type('It does not work');
  await to('Report'); await page.keyboard.press('Enter');
  await expect(page.getByText('Reported. A person will look at it.').first()).toBeVisible();
  await page.goto('#/styles/slow-river/calm-talk');
  await to('Get taste'); await page.keyboard.press('Enter');
  await expect(page.getByLabel('Name on this computer')).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByText('You have it as calm-talk')).toBeVisible();
  await page.goto('#/profiles/my-show/share');
  await expect(page.getByTestId('publish-confirm')).toBeVisible();
  await to(/^Type morning-light\/my-show/); await page.keyboard.type('morning-light/my-show');
  await to('Publish'); await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'morning-light/my-show is public' })).toBeVisible();
});

test('every text can be read in both themes', async ({ browser, baseURL }) => {
  for (const colorScheme of ['dark', 'light'] as const) {
    const c = await browser.newContext({ viewport: { width: 1600, height: 1000 }, colorScheme, baseURL, reducedMotion: 'reduce' });
    const page = await c.newPage();
    await set(page, { reset: true }); await set(page, { have: ['fast', Q, 2], own: 'my-show', handle: 'morning-light', used: { [Q]: 1 } });
    await page.goto('');
    for (const [to, ready, act] of [['#/styles', '.tile', ''], [`#/styles/${Q}`, '.words', 'Rate it'], ['#/styles/slow-river/calm-talk', '.words, #st-comments', 'Get taste'], ['#/profiles/my-show/share', '[data-testid=publish-confirm]', ''], ['#/styles/saved', '.empty', '']]) {
      await page.goto(to); await page.waitForSelector(ready); if (act) await page.getByRole('button', { name: act }).click();
      await page.waitForTimeout(300);
      const poor = await page.evaluate(() => {
        const px = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!; px.canvas.width = px.canvas.height = 1;
        const lum = () => { const [r, g, b] = [...px.getImageData(0, 0, 1, 1).data].map((v) => { const x = v / 255; return x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
        const paint = (colour: string) => { px.fillStyle = colour; px.fillRect(0, 0, 1, 1); };
        const out: string[] = []; const top = document.querySelector('[role=dialog]') ?? document.querySelector('main')!;
        for (const el of top.querySelectorAll('*')) {
          const text = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent!.trim()).join(' ').trim(); const r = el.getBoundingClientRect();
          if (!text || r.width < 2 || r.height < 2 || el.closest('.sr-only, .media, :disabled, option')) continue;
          const under: string[] = []; for (let e: Element | null = el; e; e = e.parentElement) under.unshift(getComputedStyle(e).backgroundColor);
          paint('#888'); under.forEach(paint); const back = lum(); paint(getComputedStyle(el).color); const front = lum();
          const ratio = (Math.max(back, front) + 0.05) / (Math.min(back, front) + 0.05); if (ratio < 4.5) out.push(`${ratio.toFixed(1)} ${text.slice(0, 40)}`);
        }
        return out;
      });
      expect(poor, `${colorScheme} ${to}`).toEqual([]);
      if (act) await page.keyboard.press('Escape');
    }
    await c.close();
  }
});

const look = (page: Page, name: 'Try this taste' | 'Try it') => page.getByRole('button', { name, exact: true }).click();

test('a look that is made stays, also when the site refuses the page', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await look(page, 'Try this taste'); await look(page, 'Try it');
  await page.route(`**/api/hub/styles/${Q}*`, (r) => r.fulfill({ status: 429, json: { rushes_json: 1, command: 'x', ok: false, data: { code: 'rate_limited', retry_after: 60 }, error: { kind: 'usage', message: 'no', stage: null, file: null, fix: '' }, warnings: [] } }));
  await expect(page.getByTestId('try-video')).toBeVisible({ timeout: 20_000 });
  await page.waitForTimeout(600);
  await expect(page.getByTestId('try-video')).toBeVisible();
  await expect(page.getByRole('heading', { level: 1, name: 'Quick cuts' })).toBeVisible();
});

test('a try that is refused leaves the look before it going', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await look(page, 'Try this taste'); await look(page, 'Try it');
  await expect(page.getByTestId('try')).toHaveAttribute('data-state', 'running');
  await page.route('**/calm-talk/look', (r) => r.fulfill({ status: 503, json: { rushes_json: 1, command: 'x', ok: false, data: { code: 'unreachable' }, error: { kind: 'usage', message: 'no', stage: null, file: null, fix: '' }, warnings: [] } }));
  await page.goto('#/styles/slow-river/calm-talk');
  await look(page, 'Try this taste'); await look(page, 'Try it');
  await expect(page.getByRole('alert')).toContainText('The site cannot be reached');
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByTestId('try-video')).toBeVisible({ timeout: 20_000 });
});

test('a late answer about the state takes no new look away', async ({ page }) => {
  let held = false;
  await page.route(/\/api\/hub(\?.*)?$/, async (r) => { const answer = await r.fetch(); if (held) await new Promise((x) => setTimeout(x, 1500)); await r.fulfill({ response: answer }).catch(() => undefined); });
  await page.goto('#/styles');
  await expect(tile(page, Q)).toBeVisible();
  held = true;
  await page.goto('#/profiles'); await page.goto(`#/styles/${Q}`); // both ask for the state, and it takes its time
  await look(page, 'Try this taste'); await look(page, 'Try it');
  await expect(page.getByTestId('try')).toBeVisible();
  await page.waitForTimeout(2000);
  await expect(page.getByTestId('try')).toBeVisible();
});

test('two quick clicks on Save end where the second one says', async ({ page }) => {
  let first = true;
  await page.route('**/api/hub/saved*', async (r) => { if (r.request().method() === 'POST' && first) { first = false; await new Promise((x) => setTimeout(x, 700)); } await r.continue(); });
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await page.getByRole('button', { name: 'Saved', exact: true }).click();
  await page.waitForTimeout(1500);
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeVisible();
});

test('on another device nothing is saved: the list is for the person at that computer', async ({ page }) => {
  await set(page, { away: true });
  await page.goto('#/styles');
  await expect(tile(page, Q)).toBeVisible();
  await expect(page.getByRole('button', { name: /^Save/ })).toHaveCount(0);
  await expect(page.getByRole('link', { name: /^Saved/ })).toHaveCount(0);
  await page.goto('#/styles/saved'); await page.reload(); // by an address from before
  await expect(tile(page, Q)).toBeVisible();
});

test('a save that fails is shown as what it is, also when nothing answers', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeVisible();
  await page.route('**/api/hub/saved*', (r) => r.abort());
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('It could not be saved').first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeVisible();
});

test('a click on Save counts before the saved list is there, and after another one failed', async ({ page }) => {
  await page.route('**/api/hub/saved*', async (r) => { const answer = await r.fetch(); await new Promise((x) => setTimeout(x, 900)); await r.fulfill({ response: answer }).catch(() => undefined); });
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await page.waitForTimeout(2400);
  await expect(page.getByRole('button', { name: 'Saved', exact: true })).toBeVisible();
  await page.unroute('**/api/hub/saved*');
  await page.goto('#/styles');
  const mark = (id: string, name: string) => tile(page, id).getByRole('button', { name: `Save ${name}` });
  await page.route('**/api/hub/saved*', async (r) => { if ((r.request().postData() ?? '').includes('tall-and-bold')) { await new Promise((x) => setTimeout(x, 500)); await r.fulfill({ status: 503, body: '{}' }); } else await r.continue(); });
  await mark('kitchen-table/tall-and-bold', 'Tall and bold').click({ force: true });
  await mark('slow-river/calm-talk', 'Calm talk').click({ force: true });
  await expect(page.getByText('It could not be saved').first()).toBeVisible();
  await expect(mark('slow-river/calm-talk', 'Calm talk')).toHaveAttribute('aria-pressed', 'true');
  await expect(mark(Q, 'Quick cuts')).toHaveAttribute('aria-pressed', 'true');
  await expect(mark('kitchen-table/tall-and-bold', 'Tall and bold')).toHaveAttribute('aria-pressed', 'false');
});

// ---- what a person sees is what they get
const sent = (page: Page, end: string) => { const seen: Record<string, unknown>[] = []; page.on('request', (r) => { if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith(end)) seen.push(r.postDataJSON()); }); return seen; };

test('a style that moved on is not added: the page shows the new version and asks again', async ({ page }) => {
  const got = sent(page, '/get');
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Get taste' }).click();
  await expect(page.getByRole('dialog')).toContainText('You get version 3');
  await set(page, { version: [Q, 4, { 'cut.max_pause': 1.7, 'moves.style': 'off' }] });
  await page.getByRole('dialog').getByRole('button', { name: 'Make a copy' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const note = page.getByTestId('moved');
  await expect(note).toContainText('There is a version 4 since you opened this page, so nothing was added.');
  await expect(note).toBeFocused();
  await expect(page.getByTestId('style-yours')).toHaveCount(0);
  await expect(page.locator('header .plain')).toContainText('Long pauses'); // all of the page is about the new one
  await expect(page.getByRole('region', { name: 'What it does' })).toContainText('up to 1.7 s');
  await page.getByRole('button', { name: 'Get taste' }).click();
  await expect(page.getByRole('dialog')).toContainText('You get version 4');
  await page.getByRole('dialog').getByRole('button', { name: 'Make a copy' }).click();
  await expect(page.getByTestId('style-yours')).toContainText('version 4');
  await expect(note).toHaveCount(0);
  expect(got.map((b) => b.seen)).toEqual([3, 4]);
});

test('a try is of the version on the page, and an older look says which one it is', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(page.locator('.crumb')).toContainText('Welcome');
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByTestId('for-project')).toBeVisible();
  await set(page, { version: [Q, 4] });
  await look(page, 'Try this taste');
  await expect(page.getByTestId('moved')).toContainText('There is a version 4 since you opened this page, so nothing was made.');
  await expect(page.getByTestId('try')).toHaveCount(0);
  await look(page, 'Try this taste');
  await expect(page.getByTestId('try')).toBeVisible();
  await set(page, { version: [Q, 5] });
  await expect(page.getByTestId('try')).toContainText('in version 4 of this taste', { timeout: 20_000 });
  await expect(page.getByTestId('try')).toContainText('This page shows version 5 now.');
  await expect(page.getByRole('button', { name: 'Not for me' })).toHaveCount(0); // what is offered is version 5, which nobody has tried
  await expect(page.getByRole('button', { name: 'Try this taste' })).toBeEnabled();
  await page.getByRole('button', { name: 'Close this look' }).click();
  await expect(page.getByTestId('try')).toHaveCount(0);
});

test('an update that moved on changes nothing: the new changes are shown, and somebody is asked again', async ({ page }) => {
  await set(page, { have: ['fast', Q, 1] });
  const got = sent(page, '/update');
  await page.goto(`#/styles/${Q}`);
  const yours = page.getByTestId('style-yours');
  await yours.getByRole('button', { name: 'Version 3 is out: see what changes' }).click();
  await expect(yours).toContainText('What version 3 changes');
  await set(page, { version: [Q, 4] });
  await yours.getByRole('button', { name: 'Update fast' }).click();
  await expect(yours).toContainText('Version 4 came out meanwhile, so nothing was changed.');
  await expect(yours).toContainText('You have it as fast, version 1.');
  await expect(yours).toContainText('What version 4 changes');
  await yours.getByRole('button', { name: 'Update fast' }).click();
  await expect(yours).toContainText('Updated to version 4.');
  expect(got.filter((b) => b.yes).map((b) => b.seen)).toEqual([3, 4]);
});

test('an older copy of yours is never used as if it were the version on the page', async ({ page }) => {
  await set(page, { have: ['fast', Q, 1] });
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(page.locator('.crumb')).toContainText('Welcome');
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByRole('button', { name: 'Use your version 1 for this project' })).toBeVisible();
  await look(page, 'Try this taste');
  await expect(page.getByTestId('try-video')).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole('button', { name: 'Use your version 1 for this project' })).toBeVisible(); // what was tried is version 3
  await page.getByRole('button', { name: 'See what version 3 changes' }).click();
  await expect(page.getByTestId('style-yours')).toContainText('What version 3 changes');
});

test('the sample, the settings, a rating and a report are of the version on the page', async ({ page }) => {
  await set(page, { handle: 'morning-light', have: ['fast', Q, 2] });
  const media: string[] = []; page.on('request', (r) => { if (/poster\.jpg|clip\.mp4/.test(r.url())) media.push(new URL(r.url()).searchParams.get('version') ?? ''); });
  const compared = sent(page, '/compare'), rated = sent(page, '/rating'), reported = sent(page, '/report');
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByTestId('all-settings')).toBeVisible();
  expect(new Set(media)).toEqual(new Set(['3'])); expect(new Set(compared.map((b) => b.version))).toEqual(new Set([3]));
  await page.getByRole('button', { name: 'Rate it' }).click();
  await expect(page.getByRole('form', { name: 'Your rating' })).toContainText('about version 2, the one you used');
  await page.getByRole('radio', { name: '4 of 5' }).check({ force: true });
  await page.getByRole('button', { name: 'Publish my rating' }).click();
  await expect(page.getByRole('region', { name: 'Ratings' })).toContainText('morning-light');
  await page.getByRole('button', { name: 'Report this taste' }).click();
  await page.getByLabel('What is wrong?').selectOption('broken');
  await page.getByRole('dialog').getByRole('button', { name: 'Report', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expect(rated[0].version).toBe(2); expect(reported[0].version).toBe(3);
});

test('a setting this Rushes does not know is named', async ({ page }) => {
  await page.goto('#/styles/lantern/plain-record');
  await expect(page.getByTestId('gone')).toContainText('This Rushes does not know a setting of it, so yours can look different there: captions.sparkle');
});

// ---- as a visitor
const shelf = (page: Page, id: string) => page.locator(`[data-shelf="${id}"]`);
test('shelves by kind of video, what the site picked first, and never an empty one', async ({ page }) => {
  await page.goto('#/styles');
  await expect(page.locator('[data-shelf]')).toHaveCount(4);
  await expect(page.locator('[data-shelf] h2')).toHaveText(['You on camera', 'Screen recordings', 'Voice over pictures', 'Shorts']);
  await expect(shelf(page, 'camera').locator('.tile')).toHaveCount(4);
  await set(page, { featured: ['north-room/clean-screen', 'lantern/plain-record'] });
  await page.reload();
  await expect(page.locator('[data-shelf] h2')).toHaveText(['Picked by the site', 'You on camera', 'Voice over pictures', 'Shorts']); // the one screen recording stands on the first
  await expect(shelf(page, 'featured').locator('.tile')).toHaveCount(2);
  const ids = await page.locator('main .tile').evaluateAll((all) => all.map((e) => (e as HTMLElement).dataset.style));
  expect(new Set(ids).size).toBe(ids.length); expect(ids).toHaveLength(9);
  await set(page, { reset: true }); await page.reload();
  await page.getByRole('button', { name: 'All tastes: You on camera' }).click();
  await expect(page.getByRole('radio', { name: 'You on camera' })).toBeChecked();
  await expect(page.locator('[data-shelf]')).toHaveCount(0); await expect(list(page).locator('.tile')).toHaveCount(5);
  await page.getByRole('radio', { name: 'Any video' }).check();
  await expect(page.locator('[data-shelf]')).toHaveCount(4);
  await set(page, { state: 'one' }); await page.reload();
  await expect(tile(page, Q)).toBeVisible(); await expect(page.locator('[data-shelf]')).toHaveCount(0);
});

test('styles without a sample are drawn as they are, each in its own way', async ({ page }) => {
  await page.route('**/poster.jpg*', (r) => r.fulfill({ status: 404, body: '' }));
  await page.goto('#/styles');
  await expect(page.locator('main .tile .media svg[viewBox="0 0 160 90"]')).toHaveCount(9);
  const said = await page.locator('main .tile').evaluateAll((all) => all.map((e) => {
    const svg = e.querySelector('.media svg')!; const text = svg.querySelector('text'); const box = svg.querySelector('clipPath rect')!;
    return [`${box.getAttribute('width')}x${box.getAttribute('height')}`, text ? `${text.textContent} ${text.getAttribute('font-size')} ${text.getAttribute('font-weight')} ${text.getAttribute('y')} ${getComputedStyle(text).fontFamily}` : '', svg.querySelectorAll('.cut').length].join('|');
  }));
  expect(new Set(said).size, said.join('\n')).toBe(9);
  // what only the style's own files say, not the few settings of a list
  await expect(tile(page, 'north-room/small-window').locator('.media text')).toHaveText('START WITH THE');
  expect(await tile(page, 'lantern/plain-record').locator('.media text').first().evaluate((e) => `${getComputedStyle(e).fontFamily} ${getComputedStyle(e).fontWeight}`)).toMatch(/^"?Georgia"?.* 400$/);
  const fits = await page.locator('main .media svg text').evaluateAll((all) => all.every((t) => { const b = (t as SVGTextElement).getBBox(); const c = t.closest('g')!.querySelector('rect')!.getBBox(); return b.x >= c.x - 0.5 && b.x + b.width <= c.x + c.width + 0.5; }));
  expect(fits, 'the captions stay inside their picture').toBe(true);
});

test('on a phone the row of kinds shows that it goes on, and takes the chosen one into view', async ({ browser, baseURL }) => {
  const c = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, baseURL }); const page = await c.newPage();
  await page.goto('#/styles');
  const row = page.getByRole('group', { name: 'Kind of video' });
  await expect(row).toHaveClass(/more-right/); await expect(row).not.toHaveClass(/more-left/);
  expect(await row.evaluate((e) => getComputedStyle(e).maskImage)).toContain('gradient');
  const on = page.locator('.further'); await expect(on).toBeVisible();
  await on.tap(); await expect(row).toHaveClass(/more-left/);
  // The left fade appears as soon as the row moves. Let the arrow reveal Shorts, then tap when it can receive the touch.
  const shorts = row.getByRole('radio', { name: 'Shorts' });
  await expect(shorts).toBeInViewport({ ratio: 1 });
  await shorts.tap(); await expect(shorts).toBeChecked();
  await expect(row).not.toHaveClass(/more-right/); await expect(on).toHaveCount(0);
  const chosen = row.locator('label.on');
  await expect(chosen).toHaveText('Shorts');
  await expect(chosen).toBeInViewport({ ratio: 1 });
  // Choosing a kind at the left edge moves the row back, even without the arrow.
  await row.getByRole('radio', { name: 'Screen recording' }).tap();
  await expect(row).toHaveClass(/more-right/); await expect(on).toBeVisible();
  await expect(chosen).toHaveText('Screen recording');
  await expect(chosen).toBeInViewport({ ratio: 1 });
  await c.close();
});

test('a broken link says what is wrong with it, and leads back to all styles', async ({ page }) => {
  const asked: string[] = []; page.on('request', (r) => { if (/\/api\/hub\/styles\//.test(r.url())) asked.push(r.url()); });
  for (const [to, said] of [['paper-boat', 'It ends after “paper-boat”.'], ['paper-boat/', 'It ends after “paper-boat”.'], ['Paper-Boat/Quick-Cuts', 'cannot be the name of a taste'], ['paper-boat/quick-cuts/get', 'has too many parts'], ['@NO', 'cannot be the name of somebody'], ['paper-boat/quick%2', 'cannot be the name of a taste']]) {
    await page.goto(`#/styles/${to}`);
    await expect(page.getByTestId('broken-link')).toContainText(said);
    await expect(page.getByTestId('broken-link').getByRole('link', { name: 'See all tastes' })).toHaveAttribute('href', '#/styles');
  }
  expect(asked, 'nothing is asked for a link that names nothing').toEqual([]);
  await page.goto('#/styles/Paper-Boat/Quick-Cuts.');
  await page.getByRole('link', { name: 'Open paper-boat/quick-cuts' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Quick cuts' })).toBeVisible();
  await page.goto('#/styles/paper-boat/quick-cutz');
  await expect(page.locator('main')).toContainText('Nothing is shared as paper-boat/quick-cutz right now.');
  await page.getByRole('link', { name: 'See all tastes' }).click();
  await expect(tile(page, Q)).toBeVisible();
});
