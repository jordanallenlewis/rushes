import { expect, test } from '@playwright/test';

test('home shows project state, source facts, and exactly one primary action', async ({ page }) => {
  await page.goto('');
  await expect(page.getByRole('heading', { name: /^Projects/ })).toBeVisible();
  await expect(page.locator('.btn.primary')).toHaveCount(1);
  const obs = page.locator('[data-take="obs-take"]');
  await expect(obs.getByTestId('project-status')).toHaveText('Not started');
  await expect(obs.getByRole('button', { name: 'Continue', exact: true })).toBeVisible();
  await expect(obs).toContainText('3 files (Camera, Screen, Program)');
});

test('project next action opens its start page', async ({ page }) => {
  await page.goto('');
  await page.locator('[data-take="obs-take"]').getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page).toHaveURL(/#\/new\/obs-take$/);
  await expect(page.getByRole('button', { name: 'Make the video' })).toBeVisible();
});
