import { expect, test } from '@playwright/test';
import { resetFeedback } from './util';

test.beforeEach(async ({ page }) => {
  await resetFeedback(page);
  await page.goto('#/take/sample-take/talking-head/run');
});

test('worth-a-look is capped and decision groups expand from a collapsed row', async ({ page }) => {
  const agent = page.getByRole('complementary', { name: 'Agent' });
  const worth = agent.getByRole('region', { name: 'Worth a look' });
  await expect(worth.locator('li')).toHaveCount(3);
  expect(await worth.locator('li').count()).toBeLessThanOrEqual(3);

  const decisions = agent.getByRole('region', { name: 'Agent decisions' });
  const camera = decisions.getByRole('button', { name: /Camera moves/ });
  await expect(camera).toHaveAttribute('aria-expanded', 'false');
  // A single decision shows its own title and reason inline; group-level actions wait until the group is open.
  await expect(decisions.getByText('Keep the second attempt')).toBeVisible();
  await expect(decisions.getByRole('button', { name: 'Reject all' })).toHaveCount(0);
  await camera.click();
  await expect(camera).toHaveAttribute('aria-expanded', 'true');
  await expect(decisions.getByText('Push in to 112% at 0:12')).toBeVisible();
});

test('a timed decision pins a rendered frame and rejecting a group records feedback', async ({ page }) => {
  const agent = page.getByRole('complementary', { name: 'Agent' });
  const decisions = agent.getByRole('region', { name: 'Agent decisions' });
  await decisions.getByRole('button', { name: /Camera moves/ }).click();
  await decisions.getByRole('button', { name: 'Push in to 112% at 0:12' }).click();
  await expect(page.getByLabel('Live frame')).toContainText('rendered frame');

  await decisions.getByRole('button', { name: 'Reject all' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Reject all' }).click();
  await expect(page.getByRole('status').filter({ hasText: /Marked .* for a change/ })).toBeVisible();
  await page.getByRole('tab', { name: 'Review' }).click();
  await expect(page.getByRole('button', { name: /^Save feedback/ })).toContainText('Save feedback');
  await expect(page.getByLabel('unsaved')).toBeVisible();
});

test('where-steps-run lists heavy work, lets the heavy steps choose a device and closes with Escape', async ({ page }) => {
  await page.getByRole('button', { name: 'Details' }).click();
  await page.getByRole('button', { name: 'Where steps run' }).click();
  const dialog = page.getByRole('dialog', { name: 'Where steps run' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText('Speech-to-text')).toBeVisible();
  await expect(dialog.getByText('Render', { exact: true })).toBeVisible();
  const speech = dialog.getByRole('combobox', { name: 'Device for Speech-to-text' });
  await expect(speech).toBeEnabled();
  await speech.selectOption('cpu');
  await expect(speech).toHaveValue('cpu');
  const render = dialog.getByRole('combobox', { name: 'Device for Render' }); // its encode can run on a worker (#702)
  await render.selectOption('remote');
  await expect(render).toHaveValue('remote');
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Where steps run' })).toBeFocused();
});
