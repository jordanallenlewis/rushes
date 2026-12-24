import { expect, test, type Page } from '@playwright/test';

// The Rushes account: Settings, the sidebar and the first start, against the mock's site for shared styles.
const set = (page: Page, b: Record<string, unknown>) => page.request.post('/__mock/hub', { data: b, headers: { Authorization: 'Bearer e2e' } }).then((r) => expect(r.ok()).toBe(true));
const account = (page: Page) => page.getByTestId('account');
const entry = (page: Page) => page.getByRole('complementary', { name: 'Sidebar' }).getByTestId('account-entry');
test.beforeEach(async ({ page }) => { await set(page, { reset: true }); });

test('sign in from the sidebar by keyboard, and out again', async ({ page, context }) => {
  await page.goto('#/hardware');
  await expect(entry(page)).toHaveText('Sign in');
  await entry(page).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { level: 2, name: 'Account' })).toBeVisible();
  await expect(entry(page)).toHaveAttribute('aria-current', 'page');
  await expect(account(page)).toContainText('Everything else in Rushes works without one');
  await account(page).getByRole('button', { name: 'Sign in' }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByTestId('signin-code')).toHaveText('BCDF-GHJK');
  await expect(page.getByLabel('Your code: B C D F - G H J K')).toBeVisible();
  const open = account(page).getByRole('link', { name: 'Open styles.example' });
  await expect(open).toBeFocused();
  await expect(open).toHaveAttribute('href', 'https://styles.example/hub/device?code=BCDF-GHJK');
  await expect(open).toHaveAttribute('target', '_blank');
  await expect(open).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(open).toHaveAccessibleDescription(/check that it shows this code/);
  await set(page, { confirm: 'morning-light' });
  await page.getByRole('button', { name: 'Yes, this is me' }).click();
  await expect(account(page)).toContainText('morning-light');
  await expect(account(page)).toContainText('Your account is from 1 December 2026');
  await expect(account(page).getByRole('link', { name: 'Open account' })).toHaveAttribute('href', 'https://styles.example/account');
  await expect(entry(page)).toHaveAccessibleName('Account: morning-light');
  await account(page).getByRole('button', { name: 'Sign out' }).click();
  await expect(account(page).getByRole('button', { name: 'Sign in' })).toBeFocused();
  await expect(entry(page)).toHaveText('Sign in');
  expect(context.pages()).toHaveLength(1); // nothing opens without a press
});

test('the account is named before anything is saved, and No ends it', async ({ page }) => {
  await page.goto('#/settings/account');
  await account(page).getByRole('button', { name: 'Sign in' }).click();
  await page.goto('#/profiles'); await page.goto('#/settings/account'); await page.reload();
  await expect(page.getByTestId('signin-code')).toBeVisible(); // the site asks to compare it, so it stays until the answer
  await page.getByRole('link', { name: 'Open styles.example' }).focus();
  await set(page, { confirm: 'somebody-else' });
  const ask = account(page).getByRole('alert');
  await expect(ask).toHaveText('Signed in as somebody-else. Is this you?');
  await expect(ask).toBeFocused(); // on the question: Enter alone says nothing
  await page.keyboard.press('Enter');
  await expect(entry(page)).toHaveText('Finish signing in');
  await page.reload();
  await account(page).getByRole('button', { name: 'No', exact: true }).click();
  await expect(account(page).getByRole('status')).toContainText('Nothing was saved');
  await expect(account(page).getByRole('button', { name: 'Sign in' })).toBeFocused();
  await expect(entry(page)).toHaveText('Sign in');
});

test('waiting goes on after a reload, says when the site is silent, and can be left', async ({ page }) => {
  await page.goto('#/settings/account');
  await account(page).getByRole('button', { name: 'Sign in' }).click();
  await expect(account(page).getByRole('status')).toContainText('Rushes goes on by itself');
  await page.reload();
  await expect(page.getByTestId('signin-code')).toHaveText('BCDF-GHJK');
  await set(page, { signin: { offline: true } });
  await expect(account(page).getByRole('status')).toContainText('styles.example does not answer right now');
  await account(page).getByRole('button', { name: 'Cancel' }).click();
  await expect(account(page).getByRole('button', { name: 'Sign in' })).toBeFocused();
  await expect(account(page).getByRole('alert')).toHaveCount(0);
});

for (const [why, says] of [['expired_token', 'The code ran out before it was confirmed.'], ['access_denied', 'The sign-in was refused on styles.example. Nothing changed here.'], ['no_handle', 'Choose the name others see on styles.example first']] as const)
  test(`a sign-in that ends with ${why} says so and offers a new code`, async ({ page }) => {
    await page.goto('#/settings/account');
    await account(page).getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByTestId('signin-code')).toBeVisible();
    await set(page, { signin: { state: 'failed', code: '', link: '', why, message: 'the hub said no' } });
    await expect(account(page).getByRole('alert')).toContainText(says);
    await expect(account(page).getByRole('button', { name: 'Get a new code' })).toBeFocused();
    await account(page).getByRole('button', { name: 'Get a new code' }).click();
    await expect(page.getByTestId('signin-code')).toBeVisible();
  });

test('no code: the site is offline, closed or busy', async ({ page }) => {
  await page.goto('#/settings/account');
  for (const [b, says] of [[{ state: 'nothing' }, 'styles.example cannot be reached. Try again when you are online.'], [{ state: 'closed' }, 'styles.example takes no sign-ins yet.'], [{ state: 'open', deny: ['busy', 120] }, 'Too many people are signing in or writing right now. Try again in 2 minutes.']] as const) {
    await set(page, b);
    await account(page).getByRole('button', { name: /Sign in|Get a new code/ }).click();
    await expect(account(page).getByRole('alert')).toHaveText(new RegExp(says, 'i'));
  }
});

test('signed in: offline, ended on the site, paused, and a site that is not told of the sign-out', async ({ page }) => {
  await set(page, { handle: 'morning-light', state: 'nothing' });
  await page.goto('#/settings/account');
  await expect(account(page).getByRole('status')).toContainText('This is what this computer remembers');
  await set(page, { state: 'open', paused: 'read_only' });
  await page.reload();
  await expect(account(page)).toContainText('Sharing is paused for everyone right now.');
  await expect(account(page).getByRole('link', { name: 'Open account' })).toHaveCount(1); // the one that is always there
  await set(page, { paused: 'muted' });
  await page.reload();
  await expect(account(page)).toContainText('You cannot publish, rate or comment right now. The reason is on your account page.');
  await expect(account(page).getByRole('link', { name: 'Open account' }).first()).toHaveAttribute('href', 'https://styles.example/account#shared');
  await set(page, { untold: true });
  await account(page).getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByTestId('untold')).toContainText('You are signed out on this computer. styles.example could not be told yet.');
  await set(page, { reset: true }); await set(page, { handle: 'morning-light', revoked: true });
  await page.reload();
  await expect(account(page).getByRole('alert')).toContainText('You were signed out');
  await expect(entry(page)).toHaveText('Sign in');
});

test('switched off, not there, and on another device', async ({ page }) => {
  await set(page, { state: 'off' });
  await page.goto('#/settings/account');
  await expect(entry(page)).toHaveCount(0);
  await account(page).getByRole('button', { name: 'Switch on' }).click();
  await expect(account(page).getByRole('button', { name: 'Sign in' })).toBeVisible();
  await set(page, { handle: 'morning-light', away: true });
  await page.reload();
  await expect(account(page)).toContainText('Signing in works only on the computer Rushes runs on: in the app there, or in a browser there at Rushes’ own address.');
  await expect(account(page).getByRole('button')).toHaveCount(0); await expect(account(page).getByRole('alert')).toHaveCount(0);
  await expect(entry(page)).toHaveCount(0);
  await expect(page.locator('body')).not.toContainText('morning-light');
  await page.goto('#/styles');
  await expect(page.getByRole('heading', { name: 'Find a style' })).toBeVisible();
  await expect(page.getByRole('button', { name: /^More/ })).toHaveCount(0); // neither sign in nor switch off
  await set(page, { reset: true, server: true });
  await page.goto('#/settings/account'); await page.reload();
  await expect(account(page)).toContainText('the account is switched off on it');
});

test('the page asks the site only when the account is opened', async ({ page }) => {
  await set(page, { handle: 'morning-light' });
  const asked: string[] = []; page.on('request', (r) => { if (/\/api\/hub\/./.test(r.url())) asked.push(new URL(r.url()).pathname); });
  await page.goto('#/hardware');
  await expect(entry(page)).toContainText('morning-light');
  await page.goto('#/settings');
  await page.waitForTimeout(400);
  expect(asked).toEqual([]);
  await page.goto('#/settings/account');
  await expect(account(page)).toContainText('Your account is from');
  expect(asked).toEqual(['/api/hub/account']);
});

test('the first start offers it once, folded, and goes on without it', async ({ page }) => {
  await page.goto('#/setup');
  const next = page.getByRole('button', { name: 'Continue' });
  for (let i = 0; i < 2; i++) await next.click();
  await expect(page.getByRole('heading', { name: 'Add your footage' })).toBeVisible();
  const line = page.locator('details', { hasText: 'Rushes account' });
  await expect(line).toContainText('Optional');
  await expect(line.getByRole('button', { name: 'Sign in' })).toBeHidden();
  await line.locator('summary').click();
  await expect(line).toContainText('Rushes does everything without an account');
  await line.getByRole('button', { name: 'Sign in' }).click();
  await expect(line.getByTestId('signin-code')).toHaveText('BCDF-GHJK');
  await expect(next).toBeEnabled(); // waiting holds nothing up
  await set(page, { confirm: 'morning-light' });
  await page.getByRole('button', { name: 'Yes, this is me' }).click();
  await expect(page.getByRole('dialog').getByText('Signed in as morning-light.')).toBeVisible();
  await set(page, { reset: true, away: true }); await page.reload();
  for (let i = 0; i < 2; i++) await next.click();
  await expect(page.getByRole('heading', { name: 'Add your footage' })).toBeVisible();
  await expect(line).toHaveCount(0); // on another device there is nothing to sign in to
});

test('phone and desk, dark and light: targets, width and names', async ({ browser, baseURL }) => {
  for (const colorScheme of ['dark', 'light'] as const) for (const phone of [true, false]) {
    const c = await browser.newContext({ viewport: phone ? { width: 390, height: 844 } : { width: 1440, height: 900 }, hasTouch: phone, isMobile: phone, colorScheme, baseURL });
    const page = await c.newPage();
    for (const handle of ['', 'the-long-winded-person-of-it-30']) {
      await set(page, { reset: true }); await set(page, { handle });
      await page.goto('#/settings/account'); await page.reload();
      await expect(account(page).getByRole('button').first()).toBeVisible();
      const wrong = await page.evaluate((small) => {
        const main = document.querySelector('main')!; const out = main.scrollWidth > main.clientWidth ? ['too wide'] : [];
        if (small) for (const el of main.querySelectorAll('button, a.btn')) { const r = el.getBoundingClientRect(); if (r.height < 43.5 || r.width < 43.5) out.push(`${el.textContent} ${r.width}x${r.height}`); }
        return out;
      }, phone);
      expect(wrong).toEqual([]);
      if (phone) {
        await page.getByRole('button', { name: /navigation/i }).first().click();
        await expect(page.getByRole('navigation', { name: 'Mobile' }).getByTestId('account-entry')).toBeVisible();
      }
    }
    await c.close();
  }
});
