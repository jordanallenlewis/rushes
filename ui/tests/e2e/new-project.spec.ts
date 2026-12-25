import { expect, test } from '@playwright/test';

async function expectNoHorizontalScroll(page: import('@playwright/test').Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
}

test('new project validates, uploads, chooses profile and starts', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('#/new');
  await expectNoHorizontalScroll(page);
  const input = page.getByLabel('Project name');
  await input.fill('../outside');
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page.getByText('Start with a letter or a digit.')).toBeVisible();
  await input.fill(`studio-${Date.now()}`);
  await page.getByRole('button', { name: 'Create folder' }).click();
  const footageHeading = page.getByRole('heading', { name: 'Add footage' });
  await expect(footageHeading).toBeVisible();
  await expect(footageHeading).toBeFocused();
  expect(await page.evaluate(() => scrollY)).toBe(0);
  await expectNoHorizontalScroll(page);
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await expect(page.getByRole('link', { name: 'Finish later' })).toHaveClass(/ghost/);
  await page.locator('input[type=file]').setInputFiles({ name: 'camera.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(2048) });
  await expect(page.getByTestId('take-files')).toContainText('camera.mp4');
  await page.evaluate(() => { window.scrollTo(0, 500); document.querySelector('.new-project')?.scrollTo(0, 500); });
  await page.getByRole('button', { name: 'Continue' }).click();
  const choicesHeading = page.getByRole('heading', { name: 'Choose how this project runs' });
  await expect(choicesHeading).toBeVisible();
  await expect(choicesHeading).toBeFocused();
  expect(await page.evaluate(() => scrollY)).toBe(0);
  await expectNoHorizontalScroll(page);
  const disclosure = page.locator('details.advanced');
  await expect(disclosure.locator('summary').first()).toContainText('Guided, all steps on');
  await disclosure.locator('summary').first().click();
  await expect(disclosure.locator('summary').first()).toHaveAttribute('aria-expanded', 'true');
  await expect(page.getByLabel('Pipeline preview')).toContainText('Render');
  await expect(page.getByRole('radio').first()).toHaveAccessibleName(/Talking head/);
  await expect(page.getByText(/v0\.1|stub|on the roadmap/i)).toHaveCount(0);
  await page.getByRole('radio', { name: /Screen tutorial/ }).check();
  await page.getByRole('button', { name: 'Continue' }).click();
  const startHeading = page.getByRole('heading', { name: 'Ready to start' });
  await expect(startHeading).toBeVisible();
  await expect(startHeading).toBeFocused();
  expect(await page.evaluate(() => scrollY)).toBe(0);
  await expectNoHorizontalScroll(page);
  await expect(page.getByText('Screen tutorial', { exact: true })).toBeVisible();
  await expect(page.locator('.summary')).toContainText(/How often to ask\s*Guided/);
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await page.getByRole('button', { name: 'Start run' }).click();
  await expect(page).toHaveURL(/#\/take\/studio-\d+\/screen-tutorial\/run$/);
});

test('home does not scroll sideways on a phone viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('');
  await expect(page.getByRole('heading', { name: /^Projects/ })).toBeVisible();
  await expectNoHorizontalScroll(page);
});

test('a server that fetches no footage itself is asked nothing about it, and shows no other places', async ({ page }) => {
  const asked: string[] = [];
  page.on('request', (r) => asked.push(r.url()));
  await page.goto('#/new');
  await page.getByLabel('Project name').fill(`plain-${Date.now()}`);
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page.getByRole('button', { name: 'Choose files' })).toBeVisible();
  await expect(page.getByText('Waiting for footage…')).toBeVisible();
  await expect(page.getByText(/Google Drive|Dropbox|Or choose from/)).toHaveCount(0);
  expect(asked.filter((u) => u.includes('api/imports'))).toEqual([]);
  const own = new URL(page.url()).host;
  expect(asked.filter((u) => /^https?:/.test(u) && new URL(u).host !== own)).toEqual([]);
});
