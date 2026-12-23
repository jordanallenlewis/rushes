import { expect, test } from '@playwright/test';
import { resetFeedback } from './util';

test.beforeEach(async ({ page }) => {
  await resetFeedback(page);
  await page.goto('#/take/sample-take/talking-head/run');
});

test('every decision is one short message; the unsure one asks inside its own, and nothing repeats it', async ({ page }) => {
  const agent = page.getByRole('complementary', { name: 'Agent' });
  const log = agent.getByRole('log', { name: 'Conversation with the agent' });
  await expect(log).toContainText('I kept the second take');
  await expect(agent.getByRole('region', { name: 'Worth a look' })).toHaveCount(0);
  const current = log.getByTestId('agent-question');
  await expect(current).toHaveCount(1);
  await expect(current).toContainText('1 more question after this');
  await expect(log.locator(':scope > :last-child')).toContainText('I used captions on every sentence.');
  await expect(agent.getByText('Bigger captions')).toHaveCount(0);
  await current.getByRole('button', { name: 'Key lines only' }).click();
  await expect(log.getByRole('button', { name: 'Save feedback' })).toBeVisible();
  const unsure = current.getByTestId('agent-decision');
  await expect(unsure).toHaveCount(1);
  await expect(unsure).toContainText('Does the slight zoom at 0:21 help?');
  await expect(unsure.getByRole('button', { name: 'Keep zoom' })).toBeVisible();
  await expect(unsure.getByRole('button', { name: /Preview at 0:21/ })).toBeVisible();
  const widths = await unsure.locator('.choices button').evaluateAll(buttons => buttons.map(b => b.getBoundingClientRect().width));
  expect(widths).toHaveLength(2);
  expect(widths[0]).toBeCloseTo(widths[1], 0);
  await unsure.getByText('Keep zoom').click();
  const outcome = log.getByTestId('agent-decision').filter({ hasText: 'Zoom kept.' });
  await outcome.getByRole('button', { name: 'Undo' }).click();
  await expect(unsure.getByText('Keep zoom')).toBeVisible();
  // what it says has no percentages: they wait behind Details
  const said = await log.evaluate((el) => [...el.querySelectorAll('[data-testid="agent-decision"] > p')].map((p) => p.textContent).join(' '));
  expect(said).not.toContain('%');
  // a sure choice offers Show me and Change on hover only
  const sure = log.getByTestId('agent-decision').filter({ hasText: 'I kept the second take' });
  const bar = sure.locator('.acts');
  expect(await bar.evaluate((el) => getComputedStyle(el).opacity)).toBe('0');
  await sure.hover();
  await expect.poll(() => bar.evaluate((el) => getComputedStyle(el).opacity)).toBe('1');
  // the finished steps are one quiet line that opens
  const steps = log.getByRole('button', { name: /^Finished \d+ editing steps$/ });
  await expect(steps).toHaveAttribute('aria-expanded', 'false');
  await steps.click();
  await expect(steps).toHaveAttribute('aria-expanded', 'true');
});

test('Show me pins a rendered frame, Change gives the box the moment, and an answer is kept as feedback', async ({ page }) => {
  const agent = page.getByRole('complementary', { name: 'Agent' });
  const log = agent.getByRole('log', { name: 'Conversation with the agent' });
  const timed = log.getByTestId('agent-decision').filter({ hasText: 'I zoomed in at 0:12' });
  await timed.hover();
  await timed.getByRole('button', { name: 'Show me' }).click();
  await expect(page.getByLabel('Live frame')).toContainText('rendered frame');
  await timed.hover();
  await timed.getByRole('button', { name: 'Change' }).click();
  await expect(agent.getByRole('button', { name: 'Remove reference to 0:12' })).toBeVisible();
  await expect(agent.getByLabel('Message to Rushes')).toBeFocused();

  await log.getByTestId('agent-question').first().getByRole('button', { name: 'Keep it' }).click();
  await page.getByRole('tab', { name: 'Review' }).click();
  await expect(page.locator('[data-command="review.save"]:visible')).toContainText('Save feedback');
  await expect(page.getByLabel('unsaved')).toBeVisible();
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

test('a saved answer and keep survive opening Run directly and appear in Review', async ({ page }) => {
  const log = page.getByRole('log', { name: 'Conversation with the agent' });
  try {
    await log.getByText('Key lines only', { exact: true }).click();
    await log.getByText('Keep zoom', { exact: true }).click();
    const outcome = log.getByTestId('agent-decision').filter({ hasText: 'Zoom kept.' });
    const saved = page.waitForRequest(r => r.method() === 'POST' && /\/feedback\?/.test(r.url()));
    await outcome.getByRole('button', { name: 'Save feedback' }).click();
    expect((await saved).postDataJSON().decisions).toContainEqual({ id: 'move:7a2f10c3d4', action: 'approve' });
    await expect(outcome).toContainText('Feedback saved.');
    await page.reload();
    await expect(outcome).toContainText('Feedback saved.');
    await expect(log).toContainText('You answered “Key lines only”.');
    await expect(log.getByTestId('agent-question')).toHaveCount(0);
    await page.getByRole('tab', { name: 'Review', exact: true }).click();
    await expect(page.locator('li.dec[data-id="move:7a2f10c3d4"]')).toHaveAttribute('data-state', 'kept');
  } finally {
    await resetFeedback(page);
  }
});
