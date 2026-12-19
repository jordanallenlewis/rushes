import { expect, test } from '@playwright/test';

// A mock of its own (playwright.config.ts): an empty home with the first run not done. The tests run in this order.
test('skipping every step still leads to adding footage', async ({ page }) => {
  await page.goto('');
  await page.getByRole('button', { name: 'Set up Rushes' }).click();
  await expect(page).toHaveURL(/#\/setup$/);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Choose the hardware Rushes may use');
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  await page.getByRole('button', { name: 'Skip this step' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Choose an AI service, or none');
  await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
  await page.getByRole('button', { name: /^Continue/ }).click();
  await page.getByRole('button', { name: 'Skip this step' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Add your footage');
  await page.getByRole('button', { name: 'Add footage' }).click();
  await expect(page).toHaveURL(/#\/new$/);
  // done: the home offers a project, not the setup
  await page.goto('#/');
  await expect(page.getByRole('button', { name: 'Set up Rushes' })).toHaveCount(0);
  await expect(page.locator('.btn.primary')).toHaveText('New project');
});

test('choosing in every step, then the check says what ran where', async ({ page }) => {
  await page.goto('#/setup');
  const steps = page.getByRole('navigation', { name: 'Setup steps' });
  await expect(steps.locator('[aria-current="step"]')).toContainText('Hardware');
  await expect(page.getByRole('checkbox', { name: /Example GPU 16/ })).toBeChecked();
  await expect(page.getByRole('radio', { name: 'While a run is active' })).toBeChecked();
  await expect(page.getByTestId('gpu-programs')).toContainText('example-game');
  await expect(page.locator('main')).not.toContainText(/\block(ed)?\b/i);
  await page.getByRole('radio', { name: 'For as long as the studio is open' }).check();
  await page.getByRole('checkbox', { name: /Example GPU 24/ }).uncheck();
  await page.getByRole('button', { name: 'Continue' }).click();

  await page.getByRole('button', { name: 'Use this: No AI' }).click();
  await expect(page.locator('[data-service="none"]')).toContainText('In use');
  await expect(page.getByRole('heading', { name: 'No AI' })).toBeFocused();
  await page.getByRole('button', { name: 'Continue with No AI' }).click();

  await page.getByRole('button', { name: 'Run the test' }).click();
  const rows = page.locator('[data-check]');
  await expect(rows).toHaveCount(3); // no worker row: it was turned off
  await expect(rows.first()).toContainText('Example GPU 16');
  await expect(page.locator('[data-check="skipped"]')).toContainText('No AI');
  await expect(page.locator('main')).toContainText('At the speed just measured');
  await expect(page.getByRole('button', { name: 'Continue' })).toBeFocused();
  // a result is about the choice it tested
  await steps.getByRole('button', { name: /AI/ }).click();
  await page.getByRole('button', { name: 'Use this: Local model server' }).click();
  await page.getByRole('button', { name: 'Continue with Local model server' }).click();
  await expect(page.getByRole('button', { name: 'Run the test' })).toBeVisible();
});

test('the settings page changes the same choices and releases the GPU', async ({ page }) => {
  await page.goto('#/settings');
  const studio = page.getByRole('radio', { name: 'For as long as the studio is open' });
  await page.getByRole('radio', { name: 'While a run is active' }).check(); // a test before this one chose the studio
  await studio.check();
  await expect(page.getByText('The GPU is reserved now for the open studio.')).toBeVisible();
  await expect(studio).toBeFocused();
  await page.getByRole('button', { name: 'Release the GPU' }).click();
  await expect(page.getByText('Released. Nothing was stopped.')).toBeVisible();
  await page.getByRole('button', { name: 'Use this: OpenAI API' }).click();
  await expect(page.getByLabel('Model name')).toBeFocused();
  await page.getByLabel('Model name').fill('demo-large');
  await page.getByRole('button', { name: 'Use OpenAI API' }).click();
  await expect(page.locator('[data-service="provider:openai"]')).toContainText('In use');
  await page.getByRole('button', { name: 'Use this: No AI' }).click();
  await expect(page.locator('[data-service="none"]')).toContainText('In use');
  await page.goto('#/setup');
  await page.reload();
  await expect(page.getByRole('radio', { name: 'For as long as the studio is open' })).toBeChecked();
});
