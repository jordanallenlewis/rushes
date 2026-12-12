import { expect, test } from '@playwright/test';

test('new project validates, uploads, chooses profile and starts', async ({ page }) => {
  await page.goto('#/new');
  const input = page.getByLabel('Project name');
  await input.fill('../outside');
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page.getByText('Start with a letter or a digit.')).toBeVisible();
  await input.fill(`studio-${Date.now()}`);
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page.getByRole('heading', { name: 'Add footage' })).toBeVisible();
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await page.locator('input[type=file]').setInputFiles({ name: 'camera.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(2048) });
  await expect(page.getByTestId('take-files')).toContainText('camera.mp4');
  await page.getByRole('button', { name: 'Continue' }).click();
  await expect(page.getByRole('heading', { name: 'Choose how this project runs' })).toBeVisible();
  await page.getByText('Review and pipeline choices').click();
  await expect(page.getByLabel('Pipeline preview')).toContainText('render');
  await page.getByRole('radio', { name: /screen-tutorial/ }).check();
  await page.getByRole('button', { name: 'Continue' }).click();
  await expect(page.getByRole('heading', { name: 'Ready to start' })).toBeVisible();
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await page.getByRole('button', { name: 'Start run' }).click();
  await expect(page).toHaveURL(/#\/take\/studio-\d+\/screen-tutorial\/run$/);
});
