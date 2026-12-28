import { expect, test, type Page } from '@playwright/test';

// "Keep any of this for your next video?" (#906) on a mock of its own (`--keep`): it signs the finished run off.
// SHOT=<path prefix> saves the pictures the page was checked with.
const RUN = '#/take/sample-take/talking-head';
const shot = async (page: Page, name: string) => { if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-${name}.png` }); };
const heading = (page: Page) => page.getByRole('heading', { name: 'Keep any of this for your next video?' });
test.describe.configure({ mode: 'serial' });

test('the question comes once the finished video is signed off, by keyboard alone it is answered, and undone', async ({ page }) => {
  await page.goto(`${RUN}/outputs`);
  await expect(page.getByRole('navigation', { name: 'Outputs' }).locator('[data-output]').first()).toBeVisible();
  await expect(heading(page)).toHaveCount(0);
  for (const group of ['cut', 'look', 'package']) {
    const r = await page.request.post(`api/takes/sample-take/signoff/${group}`, { headers: { Authorization: 'Bearer e2e' }, data: { profile: 'talking-head' } });
    expect(r.ok()).toBe(true);
  }
  // another page of the project only points to it
  await page.goto(`${RUN}/run`);
  await page.reload();
  const brief = page.getByTestId('keep-brief');
  await expect(brief).toBeVisible();
  await shot(page, 'brief');
  await brief.getByRole('button', { name: 'Choose' }).click();
  await expect(heading(page)).toBeVisible();
  await expect(page.getByAltText('The same scene with your changes')).toBeVisible();
  await shot(page, 'open');

  const first = page.getByRole('group', { name: 'Caption height on the frame' });
  await first.getByRole('radio', { name: 'Always' }).focus();
  await page.keyboard.press('Space');
  await expect(first.getByRole('radio', { name: 'Always' })).toBeChecked();
  await page.keyboard.press('Tab');
  await page.keyboard.press('ArrowRight');
  await expect(page.getByRole('group', { name: 'Longest pause kept' }).getByRole('radio', { checked: true })).toHaveCount(1);
  await shot(page, 'chosen');
  await page.getByRole('button', { name: 'Keep 1' }).focus();
  await page.keyboard.press('Enter');
  const said = page.getByTestId('keep-closed').getByRole('status');
  await expect(said).toHaveText(/Saved to talking-head/);
  await expect(said).toBeFocused();
  await shot(page, 'saved');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  await expect(said).toHaveText(/back to how it was/);
});

test('it does not ask again, but opens from the finished video', async ({ page }) => {
  await page.goto(`${RUN}/run`);
  await expect(page.getByRole('tab', { name: 'Outputs' })).toBeVisible();
  await page.goto(`${RUN}/outputs`);
  await expect(page.getByTestId('keep-closed')).toBeVisible();
  await expect(page.getByTestId('keep-brief')).toHaveCount(0);
  await expect(heading(page)).toHaveCount(0);
  await page.getByRole('button', { name: 'Look again' }).click();
  await expect(heading(page)).toBeFocused();
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  test('every choice fits and is a full touch target', async ({ page }) => {
    await page.goto(`${RUN}/outputs`);
    await page.getByRole('button', { name: 'Look again' }).tap();
    await expect(heading(page)).toBeVisible();
    const music = page.getByRole('group', { name: 'Music' });
    await music.getByRole('radio', { name: 'Always' }).tap();
    await shot(page, 'phone');
    await page.setViewportSize({ width: 320, height: 640 });
    await page.getByTestId('keep-style').evaluate(el => { el.scrollTop = 0; });
    await expect(page.getByRole('button', { name: 'Keep 1' })).toBeInViewport({ ratio: 1 });
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    for (const label of await page.getByTestId('keep-style').locator('.choice label').all()) {
      const box = (await label.boundingBox())!;
      expect(box.height).toBeGreaterThanOrEqual(43);
      expect(box.x + box.width).toBeLessThanOrEqual(390);
    }
    await page.getByLabel('Save to').selectOption({ label: 'a new profile' });
    await page.getByLabel('Name').fill('taken');
    await page.getByRole('button', { name: 'Keep 1' }).tap();
    await expect(page.getByRole('alert')).toHaveText(/already a profile named taken/);
    await expect(page.getByRole('alert')).toBeInViewport();
    await shot(page, 'phone-refused');
    await page.getByLabel('Name').fill('My clips');
    await page.getByRole('button', { name: 'Keep 1' }).tap();
    await expect(page.getByRole('status').filter({ hasText: 'Saved as My clips' })).toBeVisible();
  });
});
