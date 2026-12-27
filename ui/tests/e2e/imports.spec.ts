import { expect, test, type Page } from '@playwright/test';

// Footage the server fetches itself. The mock's start page stands in for the place's own window.

async function project(page: Page) {
  await page.goto('#/new');
  await page.getByRole('button', { name: 'My video is somewhere else' }).click();
  await expect(page.getByLabel('Project name')).toHaveValue(/^Video /);
}
async function pick(page: Page, place: string, file: string) {
  const [win] = await Promise.all([page.waitForEvent('popup'), page.getByRole('button', { name: place }).click()]);
  await win.getByRole('link', { name: file }).click();
  await expect(win.getByRole('heading')).toHaveText('You can close this window');
  await win.close();
}
const rows = (page: Page) => page.getByTestId('imports').getByRole('listitem');
const noSideways = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);

test('a file from Google Drive becomes the footage of the project', async ({ page }) => {
  await project(page);
  const from = page.getByRole('group', { name: 'Footage kept online' });
  await expect(from.getByRole('button', { name: 'opens a new window' })).toHaveText([/^Google Drive/, /^Dropbox/]); // a place without a name here is left out
  await pick(page, 'Google Drive', 'interview.mp4');
  await expect(page.locator('.facts')).toContainText('interview.mp4');
  await expect(rows(page)).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Make the video' })).toHaveAttribute('aria-disabled', 'false');
});

test('a recording that is in the account already is offered, and goes into the project at once', async ({ page }) => {
  await page.goto('#/new');
  await expect(page.getByText('garden walk.mp4 is already in your account.')).toBeVisible();
  await page.getByRole('button', { name: 'Use it' }).click();
  const here = page.getByTestId('here');
  await expect(here).toContainText(/garden walk\.mp4\s*8\.4 MB\. Deleted on .+ at .+ unless you edit it before then\./);
  await here.getByRole('button', { name: 'Use garden walk.mp4' }).click();
  await expect(page.locator('.facts')).toContainText('garden walk.mp4');
  await expect(page.getByText('Already in your account')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Make the video' })).toHaveAttribute('aria-disabled', 'false');
});

test('progress stays through a reload, and the button says what it waits for; cancel stops the copy', async ({ page }) => {
  await project(page);
  await pick(page, 'Dropbox', 'long talk.mov');
  await expect(rows(page)).toContainText('long talk.mov');
  await expect(rows(page)).toContainText(' of 700 MB copied from Dropbox');
  const bar = page.getByRole('progressbar', { name: 'Copying long talk.mov' });
  const before = Number(await bar.getAttribute('value'));
  await expect.poll(async () => Number(await bar.getAttribute('value')), { timeout: 15_000 }).toBeGreaterThan(before);
  await expect(page.getByText('You can close this page. The copy goes on without it.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Make the video' })).toHaveAttribute('aria-disabled', 'true');
  await expect(page.getByText('Your recording is being copied.')).toBeVisible();
  await page.reload();
  await expect(rows(page)).toContainText('long talk.mov');
  expect(Number(await bar.getAttribute('value'))).toBeGreaterThan(before);
  // by keyboard, and the focus stays in the list's place
  await page.getByRole('button', { name: 'Cancel copying long talk.mov' }).focus();
  await page.keyboard.press('Enter');
  await expect(rows(page)).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Google Drive' })).toBeFocused();
  await expect(page.getByRole('status').first()).toHaveText('Stopped copying long talk.mov');
  await page.reload();
  await expect(page.getByRole('button', { name: 'Google Drive' })).toBeVisible();
  await expect(rows(page)).toHaveCount(0);
});

test.describe('on a phone', () => {
 test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
 test('a refusal says why; the file can be chosen again or taken off the list', async ({ page }) => {
  await project(page);
  await noSideways(page);
  await pick(page, 'Google Drive', 'view only.mp4');
  await expect(rows(page)).toContainText("The owner of this file doesn't allow downloading it.");
  await noSideways(page);
  for (const b of await page.getByRole('group', { name: 'Footage kept online' }).getByRole('button').all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await rows(page).scrollIntoViewIfNeeded();
  const [win] = await Promise.all([page.waitForEvent('popup'), page.getByRole('button', { name: 'Choose again instead of view only.mp4' }).click()]);
  await expect(rows(page)).toHaveCount(0); // the old answer goes
  await win.getByRole('link', { name: 'view only.mp4' }).click();
  await win.close();
  await page.getByRole('button', { name: 'Remove view only.mp4 from this list' }).click();
  await expect(rows(page)).toHaveCount(0);
 });
});

test('the button waits for a file that is still being copied, also after a reload', async ({ page }) => {
  await project(page);
  await page.getByLabel('Video files').setInputFiles({ name: 'camera.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(2048) });
  await expect(page.locator('.facts')).toContainText('camera.mp4');
  await pick(page, 'Dropbox', 'long talk.mov');
  await expect(rows(page)).toContainText('long talk.mov');
  await page.reload();
  await expect(rows(page)).toContainText('long talk.mov');
  await expect(page.locator('.facts')).toContainText('camera.mp4');
  await page.getByRole('button', { name: 'Make the video' }).click();
  await expect(page.getByText('starts by itself when the copy is here')).toBeVisible();
  await page.getByRole('button', { name: 'Don’t start yet' }).click();
  await expect(page.getByRole('button', { name: 'Make the video' })).toBeVisible();
});

test('a window the browser holds back is explained', async ({ page }) => {
  await project(page);
  await page.evaluate(() => { window.open = () => null; });
  await page.getByRole('button', { name: 'Dropbox' }).click();
  await expect(page.getByText('The Dropbox window could not open', { exact: true })).toBeVisible();
  await expect(page.getByText('Allow pop-ups for this page in your browser, then try again.', { exact: true })).toBeVisible();
});
