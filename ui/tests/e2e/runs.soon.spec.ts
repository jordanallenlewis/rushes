import { expect, test } from '@playwright/test';
import { runLine, standing } from './util';

// On the second mock (its own fixture state), so starting a run here never shows up in the other workers' views.
// It also has no outputs listing nor file endpoint, like today's serve (GUI2 asks A1, A4).

test('a run stopped by a restart says so plainly and resumes; while it runs, the take leads with it (#16, #18)', async ({ page }) => {
  await page.goto('#/take/sample-take/screen-tutorial/run');
  const strip = page.locator('.status-strip');
  await expect(strip).toContainText('Stopped · Separating you from the background');
  await expect(runLine(page)).toContainText('Stopped at “separating you from the background”');
  const resume = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/[^/]+\/run/.test(r.url()));
  await runLine(page).getByRole('button', { name: 'Resume' }).click();
  const sent = (await resume).postDataJSON();
  expect(sent).toMatchObject({ profile: 'screen-tutorial' });
  expect(sent.from, 'every step is looked at again: an update may have changed one before the stop').toBeUndefined();
  await expect(standing(page).filter({ hasText: 'Building' })).toBeVisible();

  // Another profile's view of the same take points at the live run.
  await page.goto('#/take/sample-take/talking-head/review');
  const other = page.getByRole('status').filter({ hasText: 'A run of this project is going' });
  await expect(other).toContainText('Screen tutorial');
  await page.getByRole('button', { name: /^Run: Talking head/i }).click();
  await expect(page.getByRole('option').first()).toContainText('Screen tutorial');
  await expect(page.getByRole('option').first()).toContainText('Live');
  await page.keyboard.press('Escape');

  // The take list leads its card with the running run.
  await page.goto('');
  const card = page.locator('.card').filter({ hasText: 'sample-take' });
  await expect(card).toContainText('Building');
  await card.getByRole('button', { name: 'Watch progress', exact: true }).click();
  await expect(page).toHaveURL(/#\/take\/sample-take\/screen-tutorial\/run/);
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: 'Cancel run' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Cancel run' }).click();
  await expect(standing(page).filter({ hasText: 'Stopped' })).toBeVisible();
});

test('outputs without the listing: probes media by name and names the text files it cannot send', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/outputs');
  const pane = page.locator('section.pane');
  await expect(pane.locator('video')).toHaveAttribute('src', /\/master/);
  const list = page.getByRole('navigation', { name: 'Outputs' });
  await list.getByRole('button', { name: /^Thumbnails/ }).click();
  await expect(pane.locator('.grid3 img')).toHaveCount(3);
  const folder = page.getByRole('region', { name: 'Files in the output folder' });
  await expect(folder).toContainText('sends images and videos only');
  await expect(folder).toContainText('captions.srt');
  await expect(list).toContainText(/checks passed/);
  await expect(folder.getByRole('button', { name: 'Open the output folder' })).toBeVisible();
});
