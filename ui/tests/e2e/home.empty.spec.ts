import { expect, test } from '@playwright/test';

// A mock of its own (playwright.config.ts): no project yet and the first run not done. The tests run in this order.
test('the first run opens once by itself; the empty list is one line, one action and the example', async ({ page }) => {
  await page.goto('');
  const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
  await expect(sheet).toBeVisible(); // first launch
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await page.keyboard.press('Escape');
  await expect(sheet).toBeHidden();
  await expect(page).toHaveURL(/#\/$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Drop footage to start a project' })).toBeVisible();
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await expect(page.locator('.btn.primary')).toHaveText('New project');
  await expect(page.getByRole('list', { name: 'How it works' })).toHaveCount(0); // no three-card explainer
  // closing is not finishing: the setup is still offered, but it does not open by itself again
  await page.reload();
  await expect(page.getByRole('button', { name: 'Set up Rushes' })).toBeVisible();
  await expect(sheet).toBeHidden();
  await page.getByRole('button', { name: 'Open the example' }).click();
  await expect(page).toHaveURL(/#\/new\/sample-take$/);
});

test('footage dropped on the project list starts a project with it', async ({ page }) => {
  await page.goto('');
  await expect(page.locator('article[data-take]').first()).toBeVisible();
  const data = await page.evaluateHandle(() => {
    const d = new DataTransfer();
    d.items.add(new File([new Uint8Array(2048)], 'clip.mp4', { type: 'video/mp4' }));
    return d;
  });
  await page.dispatchEvent('main.home', 'dragover', { dataTransfer: data });
  await expect(page.getByText('Drop to start a project with this footage')).toBeVisible();
  await page.dispatchEvent('main.home', 'drop', { dataTransfer: data });
  await expect(page).toHaveURL(/#\/new\/video-\d{4}-\d\d-\d\d$/);
  await expect(page.getByText('clip.mp4').first()).toBeVisible();
});
