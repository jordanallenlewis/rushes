import { expect, test, type Page } from '@playwright/test';

// Shared styles (#826, #827): a mock of its own, since these change who is signed in and which profiles there are.
const Q = 'paper-boat/quick-cuts';
const set = (page: Page, b: Record<string, unknown>) => page.request.post('/__mock/hub', { data: b, headers: { Authorization: 'Bearer e2e' } }).then((r) => expect(r.ok()).toBe(true));
const list = (page: Page) => page.getByTestId('style-list');
const tile = (page: Page, id: string) => page.locator(`[data-style="${id}"]`);
test.beforeEach(async ({ page }) => { await set(page, { reset: true }); });

test('from the Styles page to a shared one that moves, by mouse and by keyboard, and nothing loads before', async ({ page }) => {
  const asked: string[] = []; page.on('request', (r) => asked.push(r.url()));
  await page.goto('#/profiles');
  await page.getByRole('link', { name: 'Find more styles' }).press('Enter'); // no pointer, or it may rest on a tile
  await expect(page.getByRole('heading', { level: 1, name: 'Find a style' })).toBeVisible();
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
  await page.getByRole('radio', { name: 'Upright for phones' }).check();
  await expect(list(page).getByRole('link')).toHaveText(['Tall and bold', 'Small window']);
  await page.getByRole('radio', { name: 'Any video' }).check();
  await page.getByLabel('Pace').selectOption('Slow');
  await expect(list(page).getByRole('link')).toHaveText(['Calm talk', 'Wide and quiet']);
  await list(page).getByRole('link', { name: 'Calm talk' }).click();
  await page.getByRole('link', { name: 'All styles' }).click();
  await expect(list(page).getByRole('link')).toHaveText(['Calm talk', 'Wide and quiet']);
  await page.getByRole('searchbox').fill('zebra');
  await expect(page.getByRole('heading', { name: 'No style fits' })).toBeVisible();
  await page.getByRole('button', { name: 'Show all styles' }).click();
  await expect(tile(page, Q)).toBeVisible();
});

test('500 styles come a page at a time', async ({ page }) => {
  await set(page, { state: 'many' });
  await page.goto('#/styles');
  await expect(list(page).locator('.tile')).toHaveCount(24);
  await page.getByRole('button', { name: 'Show more' }).click();
  await expect(list(page).locator('.tile')).toHaveCount(48);
});

for (const [state, title] of [['closed', 'Shared styles are not open yet'], ['nothing', 'The site cannot be reached'], ['empty', 'Share the first style'], ['off', 'Shared styles are switched off']] as const)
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
  await first.getByRole('link', { name: /^Open your (styles|profiles)$/ }).click();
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
  await expect(page.getByRole('heading', { name: 'You share no style yet' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Open your styles' })).toBeVisible();
  await page.goto('#/styles/@nobody-here');
  await expect(page.getByRole('heading', { name: 'nobody-here shares no style right now' })).toBeVisible();
});

test('a style that cannot be checked is not taken, and the dialog keeps the keyboard', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Get this style' }).click();
  await set(page, { deny: ['bad_signature', 0] });
  const box = page.getByRole('dialog');
  await box.getByRole('button', { name: 'Get this style' }).click();
  await expect(box).toContainText('Rushes only takes styles whose list it can verify');
  // The button was disabled while it asked, so the focus is on nothing: Tab and Escape are still the dialog's.
  await page.keyboard.press('Tab');
  expect(await box.evaluate((e) => e.contains(document.activeElement))).toBe(true);
  await page.evaluate(() => (document.activeElement as HTMLElement).blur());
  await page.keyboard.press('Escape');
  await expect(box).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Get this style' })).toBeVisible();
});

test('signed out, rating, commenting, reporting and sharing ask to sign in, and go on afterwards', async ({ page }) => {
  await set(page, { own: 'my-show' });
  await page.goto(`#/styles/${Q}`);
  const box = page.getByRole('region', { name: 'Sign in' });
  for (const name of ['Rate it', 'Write a comment']) {
    await page.getByRole('button', { name }).click();
    await expect(box.first()).toBeVisible();
    await page.getByRole('button', { name: 'Not now' }).click();
    await expect(box).toHaveCount(0);
  }
  await page.getByRole('button', { name: 'Report', exact: true }).first().click();
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Sign in' })).toBeVisible();
  await page.keyboard.press('Escape');
  await page.goto('#/profiles/my-show/share');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByRole('link', { name: 'Open styles.example' }).focus();
  await set(page, { confirm: 'morning-light' });
  await page.getByRole('button', { name: 'Yes, this is me' }).click();
  await expect(page.getByRole('textbox', { name: 'Name' })).toBeFocused(); // the keyboard goes on where the sign-in was
});

test('without the site: the copy with its date, and yours still works', async ({ page }) => {
  await set(page, { state: 'down', have: ['fast', Q, 2] });
  await page.goto('#/styles');
  await expect(page.getByTestId('copy-of')).toContainText('19 December 2026');
  await tile(page, 'slow-river/calm-talk').getByRole('link').click();
  await expect(page.getByTestId('copy-of')).toContainText('You can get this style when the site answers again');
  await expect(page.getByRole('button', { name: 'Get this style' })).toHaveCount(0);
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
  await expect(page.getByRole('link', { name: 'Open account' })).toHaveAttribute('href', 'https://styles.example/account');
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
  await expect(page.getByRole('heading', { name: 'This style is not shared any more' })).toBeVisible();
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
  await page.getByRole('link', { name: 'Find more styles' }).click();
  await expect(page.getByText('For your project sample-take.')).toBeVisible();
  await tile(page, Q).getByRole('link').click();
  await expect(page.getByText('For your project sample-take')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Try it on sample-take' })).toBeVisible();
  await expect(page.getByLabel('compared with').locator('option:checked')).toHaveText('Vlog, chosen now');
  await page.getByRole('button', { name: 'Get this style' }).click();
  const dialog = page.getByRole('dialog', { name: 'Get Quick cuts' });
  await expect(dialog.getByLabel(/^Name in your (styles|profiles)$/)).toBeFocused();
  await dialog.getByLabel(/^Name in your (styles|profiles)$/).fill('talking-head');
  await expect(dialog.getByRole('button', { name: 'Get this style' })).toBeDisabled();
  await dialog.getByLabel(/^Name in your (styles|profiles)$/).fill('My fast one');
  await dialog.getByRole('button', { name: 'Get this style' }).click();
  await page.getByRole('button', { name: 'Use it for sample-take' }).click();
  await expect(page.getByRole('radio', { name: /My Fast One/ })).toBeChecked();
});

test('try it on a video of yours, then keep it or not', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  for (const keep of [false, true]) {
    await page.getByRole('button', { name: 'Try it on my video' }).click();
    await page.getByLabel('Which project?').selectOption('sample-take');
    await page.getByRole('button', { name: 'Make a draft' }).click();
    await expect(page.getByTestId('try')).toContainText('Making a draft of sample-take');
    await expect(page.getByTestId('try-video')).toBeVisible({ timeout: 20_000 });
    if (keep) {
      await page.getByRole('button', { name: 'Keep this style' }).click();
      await page.getByRole('dialog', { name: 'Keep Quick cuts' }).getByRole('button', { name: 'Keep this style' }).click();
      await expect(page.getByTestId('style-yours')).toContainText('You have it as quick-cuts, version 3.');
      await expect(page.getByRole('button', { name: 'Use it for sample-take' })).toBeVisible();
    } else {
      await page.getByRole('button', { name: 'Not for me' }).click();
      await expect(page.getByTestId('try-video')).toHaveCount(0);
      await expect(page.getByRole('button', { name: 'Try it on my video' })).toBeFocused();
      await expect(page.getByText('The draft is in the trash.').first()).toBeVisible();
    }
  }
});

test('a try that is stopped leaves no draft behind', async ({ page }) => {
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Try it on my video' }).click();
  await page.getByLabel('Which project?').selectOption('sample-take');
  await page.getByRole('button', { name: 'Make a draft' }).click();
  const gone = page.waitForRequest((r) => r.method() !== 'GET' && /projects|delete|trash/.test(r.url()) && (r.postData() ?? '').includes('paper-boat--quick-cuts'));
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  await gone;
  await expect(page.getByTestId('try')).toHaveCount(0);
});

test('an update shows what it changes, keeps your changes, and one click goes back', async ({ page }) => {
  await set(page, { have: ['fast', Q, 2] });
  const asked: string[] = []; page.on('request', (r) => { if (/\/api\/hub\/./.test(r.url())) asked.push(r.url()); });
  await page.goto('#/profiles/fast');
  await expect(page.getByRole('link', { name: 'Its shared style' })).toBeVisible();
  await page.waitForTimeout(500);
  expect(asked, 'opening Styles asks the site nothing (SECURITY.md)').toEqual([]);
  await page.getByRole('button', { name: 'Check for updates' }).click();
  await page.getByRole('link', { name: 'See the update' }).click();
  const yours = page.getByTestId('style-yours');
  await expect(yours).toContainText('What version 3 changes');
  await expect(yours).not.toContainText('yours stays'); // what does not change is no change
  await expect(yours).toContainText('Your own changes stay: Caption size.');
  await yours.getByRole('button', { name: 'Update fast' }).click();
  await expect(yours).toContainText('version 3');
  await yours.getByRole('button', { name: 'Back to version 2' }).click();
  await expect(yours).toContainText('You have it as fast, version 2.');
});

test('sign in with a code, rate, comment, answer and report; other people\'s words stay words', async ({ page, context }) => {
  await page.goto(`#/styles/${Q}`);
  await expect(page.getByText('<b>Works well</b> for me')).toBeVisible();
  await page.getByRole('button', { name: 'Rate it' }).click();
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByTestId('signin-code')).toHaveText('BCDF-GHJK');
  const link = page.getByRole('link', { name: 'Open styles.example' });
  await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(link).toHaveAttribute('target', '_blank');
  await set(page, { confirm: 'morning-light' });
  await page.getByRole('button', { name: 'Yes, this is me' }).click();
  await expect(page.getByRole('form', { name: 'Your rating' })).toBeVisible();
  await page.getByRole('radio', { name: '4 of 5' }).check();
  await page.getByText('Rate single parts').click();
  await page.getByRole('radio', { name: '5 of 5' }).check();
  await page.getByRole('group', { name: 'Captions' }).getByRole('button', { name: 'Good' }).click();
  await page.getByLabel('What do you like? (optional)').fill('Easy to follow');
  await page.getByRole('button', { name: 'Publish my rating' }).click();
  await expect(page.getByText('Easy to follow')).toBeVisible();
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
  await expect(page.getByText('This is your style. Others rate it')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Rate it' })).toHaveCount(0);
  await expect(page.getByText('Author', { exact: true })).toHaveCount(1);
});

test('share a style: all of it is shown, the name is typed, and it can be withdrawn', async ({ page }) => {
  await set(page, { handle: 'morning-light', own: 'my-show' });
  await page.goto('#/profiles/my-show');
  await page.getByRole('link', { name: 'Share this style' }).click();
  await expect(page.getByRole('heading', { name: 'What becomes public' })).toBeVisible();
  await expect(page.getByText('Words you look for can be private')).toBeVisible();
  const exact = page.getByRole('region', { name: 'What becomes public' });
  await expect(exact).toContainText('My own style');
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
    for (const [to, ready] of [['#/styles', '[data-testid=style-list]'], [`#/styles/${Q}`, '#st-comments'], ['#/styles/the-long-winded-person-of-it/a-name-that-somebody-really-did-type-out-in-full-for-a-style', '.rows'], ['#/profiles/my-show/share', '[data-testid=publish-confirm]']]) {
      await page.goto(to); await page.waitForSelector(ready);
      const wrong = await page.evaluate(() => {
        const main = document.querySelector('main')!; const out = main.scrollWidth > main.clientWidth ? [`${main.scrollWidth - main.clientWidth}px too wide`] : [];
        for (const el of main.querySelectorAll('button, select, input:not([type=radio]), a.btn, summary, fieldset label')) { const r = el.getBoundingClientRect(); if (r.width && (r.height < 43.5 || r.width < 43.5)) out.push(`${Math.round(r.width)}x${Math.round(r.height)} ${el.textContent?.trim().slice(0, 30)}`); }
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
  await expect(page.getByRole('heading', { name: 'New styles have to wait a little' })).toBeVisible();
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
  await expect(page.getByRole('alert')).toHaveText('You cannot add anything there right now. The reason is on your account page. Finding and getting styles still works.');
  await expect(page.getByRole('link', { name: 'Open account' })).toHaveAttribute('href', 'https://styles.example/account#shared');
  await expect(page.getByLabel('Your comment')).toHaveValue('Thank you for this');
});

test('when the site takes in no more today, what was written stays, and reading goes on', async ({ page }) => {
  await set(page, { handle: 'morning-light', own: 'my-show', refuse: ['busy', 30000] });
  const said = 'The site takes in no more today. Nothing was stored there. Finding and getting styles still works. Try again tomorrow.';
  await page.goto(`#/styles/${Q}`);
  await page.getByRole('button', { name: 'Write a comment' }).click();
  await page.getByLabel('Your comment').fill('Thank you for this');
  await page.getByRole('button', { name: 'Comment', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText(said);
  await expect(page.getByLabel('Your comment')).toHaveValue('Thank you for this');
  await page.getByRole('button', { name: 'Rate it' }).click();
  await page.getByRole('radio', { name: '4 of 5' }).check();
  await page.getByLabel('What do you like? (optional)').fill('Easy to follow');
  await page.getByRole('button', { name: 'Publish my rating' }).click();
  await expect(page.getByRole('form', { name: 'Your rating' })).toContainText(said);
  await expect(page.getByLabel('What do you like? (optional)')).toHaveValue('Easy to follow');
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

test('an old list of blocked styles is said on the list, on a style and on the page of a person', async ({ page }) => {
  await page.goto('#/styles');
  await expect(tile(page, Q)).toBeVisible();
  await expect(page.getByTestId('list-old')).toHaveCount(0);
  await set(page, { old: '2026-12-10T08:00:00Z' });
  for (const [to, ready] of [['#/profiles', 'main'], ['#/styles', '[data-testid=style-list]'], [`#/styles/${Q}`, '#st-comments'], ['#/styles/@paper-boat', '[data-testid=style-list]']]) {
    await page.goto(to); if (to === '#/styles') await page.reload();
    await page.waitForSelector(ready);
    if (to !== '#/profiles') await expect(page.getByTestId('list-old')).toHaveText('The list of blocked styles is from 10 December 2026, and no newer one came. A style that was blocked since then may still be shown here.');
  }
});
