import { expect, test } from '@playwright/test';

// #1074: a Short is its first and its last sentence, in the order of the finished video.
test('outputs: a Short is chosen by its first and last sentence, saved, built and removed', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/outputs');
  await page.getByRole('navigation', { name: 'Outputs' }).getByRole('button', { name: 'Choose the Shorts' }).click();
  const pick = page.getByRole('region', { name: 'Sentences of the video' });
  const mine = page.getByRole('region', { name: 'Chosen Shorts' });
  await expect(mine).toContainText('Rushes picks the Shorts');
  await expect(pick.getByRole('listitem').first()).toContainText('Opening');

  // the opening and the first two sentences of the body: 4, 0, 1
  await pick.getByRole('button', { name: /Here is the part/ }).first().click();
  await expect(pick.getByRole('status')).toHaveText('Now press the last sentence.');
  await pick.getByRole('button', { name: /It shows how a take/ }).click();
  await expect(pick.locator('button.on')).toHaveCount(3);
  await expect(pick.locator('button.on').first()).toContainText('First');
  await expect(pick.locator('button.on').last()).toContainText('Last');
  const saved = page.waitForRequest((r) => r.method() === 'POST' && /\/shorts/.test(r.url()));
  await pick.getByRole('button', { name: 'Add Short' }).click();
  expect((await saved).postDataJSON()).toEqual({ shorts: [{ from: 4, to: 1 }] });
  await expect(mine.getByRole('listitem')).toHaveCount(1);
  await expect(mine.getByRole('listitem')).toContainText('Here is the part that surprises people. Welcome to this short sample.');

  // pressing an earlier sentence second starts again from there
  await pick.getByRole('button', { name: /And that is the whole idea/ }).click();
  await pick.getByRole('button', { name: /The captions follow/ }).click();
  await expect(pick.getByRole('status')).toHaveText('Now press the last sentence.');
  await pick.getByRole('button', { name: 'Clear' }).click();

  // the opening plays twice: with the line after its own place the shorter passage is used, and the marks say which
  await pick.getByRole('button', { name: /Here is the part/ }).first().click();
  await pick.getByRole('button', { name: /The captions follow/ }).click();
  await expect(pick.getByRole('status')).toContainText('A line you pressed plays twice. The shorter passage is used.');
  await expect(pick.locator('button.on')).toHaveCount(2);
  await expect(pick.getByRole('button', { name: /Here is the part/ }).last()).toContainText('First');
  await expect(pick.getByRole('button', { name: /Here is the part/ }).first()).toContainText('Opening');
  await pick.getByRole('button', { name: 'Clear' }).click();

  await page.route(/\/api\/takes\/sample-take\/run/, (route) => route.abort());
  const run = page.waitForRequest((r) => r.method() === 'POST' && /\/api\/takes\/sample-take\/run/.test(r.url()));
  await mine.getByRole('button', { name: 'Make the Shorts' }).click();
  await run;
  await mine.getByRole('button', { name: 'Remove Short 1' }).click();
  await expect(mine).toContainText('Rushes picks the Shorts');
});
