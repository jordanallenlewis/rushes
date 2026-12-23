import { expect, test } from '@playwright/test';
import { resetFeedback, submitChange } from './util';

test.beforeEach(async ({ page }) => {
  await resetFeedback(page);
  await page.route('**/api/runs', r => r.fulfill({ json: { rushes_json: 1, command: 'serve runs', ok: true, warnings: [], data: [] } }));
  await page.goto('#/take/sample-take/talking-head/run');
});

test('every decision is one short message; the unsure one asks inside its own, and nothing repeats it', async ({ page }) => {
  const agent = page.getByRole('complementary', { name: 'Agent' });
  const log = agent.getByRole('log', { name: 'Conversation with the agent' });
  await expect(log).toContainText('I kept the second take');
  await expect(agent.getByRole('region', { name: 'Worth a look' })).toHaveCount(0);
  const current = log.getByTestId('agent-question');
  await expect(current).toHaveCount(1);
  await expect(current).toContainText('Optional, 1 of 2');
  await expect(log.locator(':scope > :last-child')).toContainText('Which lines should have captions?');
  await expect(agent.getByText('Bigger captions')).toHaveCount(0);
  await current.getByRole('button', { name: /Every sentence/ }).click();
  await expect(log.getByText('Kept: every sentence')).toBeVisible();
  await expect(current).toContainText('Optional, 2 of 2');
  const unsure = current.getByTestId('agent-decision');
  await expect(unsure).toHaveCount(1);
  await expect(unsure).toContainText('Does the slight zoom at 0:21 help?');
  await expect(unsure.getByRole('button', { name: 'Keep zoom' })).toBeVisible();
  await expect(unsure.getByRole('button', { name: /Preview at 0:21/ })).toBeVisible();
  const widths = await unsure.locator('.choices button').evaluateAll(buttons => buttons.map(b => b.getBoundingClientRect().width));
  expect(widths).toHaveLength(2);
  expect(widths[0]).toBeCloseTo(widths[1], 0);
  await unsure.getByText('Keep zoom').click();
  await expect(log.getByText('Kept: zoom')).toBeVisible();
  await expect(current).toHaveCount(0);
  const sure = log.getByTestId('agent-decision').filter({ hasText: 'I kept the second take' });
  const menu = sure.getByRole('button', { name: /^Actions for/ });
  await expect(menu).toBeVisible();
  await menu.press('Enter');
  await expect(sure.getByRole('button', { name: 'Change' })).toBeVisible();
  const steps = log.getByRole('button', { name: /^\d+ steps completed$/ });
  await expect(steps).toHaveAttribute('aria-expanded', 'false');
  await steps.click();
  await expect(steps).toHaveAttribute('aria-expanded', 'true');
});

test('a linked time pins a rendered frame and Change gives the box the moment', async ({ page }) => {
  const agent = page.getByRole('complementary', { name: 'Agent' });
  const log = agent.getByRole('log', { name: 'Conversation with the agent' });
  const timed = log.getByTestId('agent-decision').filter({ hasText: 'I zoomed in at 0:12' });
  await timed.getByRole('button', { name: '0:12', exact: true }).click();
  await expect(page.getByLabel('Live frame')).toContainText('rendered frame');
  await timed.getByRole('button', { name: /^Actions for/ }).click();
  await timed.getByRole('button', { name: 'Change' }).click();
  await expect(agent.getByRole('button', { name: 'Remove reference to Zoom, 0:12' })).toBeVisible();
  await expect(agent.getByLabel('Message to Rushes')).toBeFocused();

  await agent.getByRole('button', { name: /Remove reference/ }).click();
  await expect(agent.getByText('About Zoom, 0:12')).toHaveCount(0);
  await log.getByTestId('agent-notes').getByRole('button', { name: 'Watch 0:21' }).click();
});

test('where-steps-run lists heavy work, lets the heavy steps choose a device and closes with Escape', async ({ page }) => {
  await page.getByRole('button', { name: 'Details', exact: true }).click();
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

test('an offered choice posts one contextual change, survives reload and supports Undo', async ({ page }) => {
  const log = page.getByRole('log', { name: 'Conversation with the agent' });
  const body = await submitChange(page, () => log.getByRole('button', { name: 'Key lines only' }).click());
  expect(body).toMatchObject({ mode: 'change', words: 'Key lines only', text: 'Captions: key lines only, instead of every sentence' });
  const reply = log.getByTestId('thread-message').filter({ hasText: 'Changed: Captions:' }).last();
  await expect(reply.getByText('Undo')).toBeVisible();
  await page.reload();
  await expect(log.getByTestId('thread-message').getByText('Key lines only', { exact: true }).last()).toBeVisible();
  await reply.getByText('Undo').click();
  await expect(log.getByTestId('thread-message').last()).toContainText('Undone.');
});

test('compare source takes, inspect a score and send the numbered choice', async ({ page }) => {
  await page.getByRole('button', { name: 'Compare 2 takes' }).click();
  const options = page.getByRole('region', { name: 'Deciding between' });
  await expect(options.getByText('Recommended')).toBeVisible();
  const score = options.getByText('Take 1, score: 0.41');
  await expect(score).toBeHidden();
  await options.locator('summary').first().click();
  await expect(score).toBeVisible();
  await options.getByRole('button', { name: /Play Take 1 at 0:03, 2.1 seconds/ }).click();
  const clip = options.locator('video');
  await expect(clip).toHaveAttribute('src', /source\/take\.mp4/);
  await expect.poll(() => clip.evaluate(el => (el as HTMLVideoElement).currentTime)).toBeGreaterThanOrEqual(3.19);
  const turn = await submitChange(page, () => options.getByRole('button', { name: 'Use take 1' }).click());
  expect(turn).toMatchObject({ mode: 'change', words: 'Use take 1', text: 'Script line 3: use take 1' });
  const reply = page.getByTestId('thread-message').filter({ hasText: 'Changed: Script line 3:' }).last();
  await reply.getByText('Undo').click();
  await expect(page.getByTestId('thread-message').last()).toContainText('Undone.');
});
