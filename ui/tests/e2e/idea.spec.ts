// A video without a recording (#904): one sentence, then its storyboard, then other words for one line.
import { expect, test } from '@playwright/test';

test('a sentence becomes a storyboard, and a line says something else', async ({ page }) => {
  const name = `boat-${Date.now()}`;
  await page.goto('#/new');
  await page.getByLabel('Project name').fill(name);
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page.getByRole('heading', { name: 'No footage?' })).toBeVisible();
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  const start = page.getByRole('button', { name: 'Make a storyboard from it' });
  await expect(start).toBeDisabled();
  await page.getByLabel('Say in one sentence what the video should be').fill('A boat lay under the harbour. Two tractors pulled it out.');
  await start.click();
  await expect(page).toHaveURL(new RegExp(`#/take/${name}/idea/storyboard$`));
  await expect(page.getByRole('heading', { name: 'Writing the script and speaking it' })).toBeVisible();

  const says = page.getByLabel('Says');
  const send = page.getByRole('button', { name: 'Say this instead' });
  await expect(says).toHaveValue('A boat lay under the harbour.');
  await expect(send).toBeDisabled();
  await page.locator('[data-part]').nth(1).click();
  await expect(says).toHaveValue('Two tractors pulled it out.');

  // a number that is not in the idea: it is said, and the line asks whether it is right and where it comes from
  await says.fill('Two tractors pulled it out in 42 minutes.');
  await send.click();
  await expect(page.getByText('The number 42 is not in your idea.')).toBeVisible();
  await expect(send).toBeDisabled();
  await expect(page.locator('.panel-body h2')).toHaveText(/42 minutes/);
  await page.getByLabel('Where it comes from').fill('The log of the harbour');
  await send.click();
  await expect(page.locator('.panel-body h2')).toHaveText(/42 minutes/);
  await expect(page.getByText('The number 42 is not in your idea.')).toHaveCount(0);
  await expect(says).toHaveValue('Two tractors pulled it out in 42 minutes.');
});

test('a server without it, and a project with footage, show no second way in', async ({ page }) => {
  await page.goto('#/new');
  await page.getByLabel('Project name').fill(`film-${Date.now()}`);
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page.getByRole('heading', { name: 'No footage?' })).toBeVisible();
  await page.locator('input[type=file]').setInputFiles({ name: 'camera.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(2048) });
  await expect(page.getByTestId('take-files')).toContainText('camera.mp4');
  await expect(page.getByRole('heading', { name: 'No footage?' })).toHaveCount(0);

  await page.route('**/api/contract', async (r) => { const got = await (await r.fetch()).json(); got.data.serve.capabilities.idea = false; await r.fulfill({ json: got }); });
  await page.reload();
  await page.goto('#/new');
  await page.getByLabel('Project name').fill(`none-${Date.now()}`);
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page.getByText('Waiting for footage…')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'No footage?' })).toHaveCount(0);
});
