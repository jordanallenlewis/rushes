import { expect, test } from '@playwright/test';
import { submitChange } from './util';

test('ask, change, reload, undo, answer and open the phone sheet', async ({ page }) => {
  const messages: {id: string; from: string; text: string; at: string; undoable?: boolean}[] = [];
  await page.route('**/api/takes/*/thread*', async route => {
    const request = route.request();
    let data: object = { messages };
    if (request.method() === 'POST') {
      const { mode, text, words, undo } = request.postDataJSON();
      const at = new Date().toISOString();
      const message = { id: 'm' + (messages.length + 1), from: 'you', text: words ?? text, at };
      if (undo) messages.find(m => m.id === undo)!.undoable = false;
      const reply = { id: 'm' + (messages.length + 2), from: 'rushes', at,
        text: mode === 'ask' ? 'The opening introduces the topic.' : mode === 'undo' ? 'Undone.' :
          words ? "I can't change that yet." : 'Removed the music.',
        ...(words ? { status: 'noted' } : mode === 'change' ? { status: 'applied', undoable: true } : {}) };
      messages.push(message, reply);
      data = { message, reply, run: null };
    }
    await route.fulfill({ json: { rushes_json: 1, command: 'thread', ok: true, data, warnings: [] } });
  });
  await page.goto('#/take/sample-take/talking-head/run');
  const box = page.getByLabel('Message to Rushes');
  await expect(page.getByText('Answering: Captions')).toHaveCount(0);
  await expect(page.getByText('Which lines should have captions?')).toBeVisible();
  await box.fill('Why this opening?');
  await box.press('Enter');
  await expect(page.getByText('The opening introduces the topic.')).toBeVisible();
  await page.getByText('Write another answer').click();
  await expect(page.getByText('Answering: Captions')).toBeVisible();
  await page.getByRole('button', { name: 'Cancel reply' }).click();
  await expect(box).toHaveAttribute('placeholder', 'Ask or request a change');
  await box.fill('No music');
  await box.press('Enter');
  const confirm = page.getByRole('button', { name: /Make change|Go ahead/ });
  const undo = page.getByRole('button', { name: 'Undo', exact: true });
  await expect(confirm.or(undo).first()).toBeVisible();
  if (await confirm.isVisible()) await confirm.click();
  await expect(undo).toBeVisible();
  const shots = process.env.RUSHES_AGENT_SHOTS;
  if (shots) {
    for (const colorScheme of ['dark', 'light'] as const) {
      await page.emulateMedia({ colorScheme });
      await page.screenshot({ path: `${shots}/desktop-${colorScheme}.png`, animations: 'disabled' });
    }
  }
  await page.reload();
  await undo.click();
  await expect(page.getByText('Undone.')).toBeVisible();
  await page.getByRole('button', { name: 'How often to ask' }).click();
  await page.getByRole('radio', { name: 'Hands-on' }).check();
  await page.keyboard.press('Escape');
  await page.getByText('Write another answer').click();
  await expect(box).toHaveAttribute('placeholder', 'Ask or request a change');
  await expect(page.getByText('Something else…')).toHaveCount(0);
  await box.fill('Just the introduction');
  const change = await submitChange(page, () => box.press('Enter'));
  expect(change).toMatchObject({ mode: 'change', text: 'Captions: just the introduction, instead of every sentence', words: 'Just the introduction' });
  await expect(page.getByText('Just the introduction', { exact: true })).toBeVisible();
  await expect(page.getByTestId('thread-message').last()).toContainText("I can't change that yet.");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Agent, 1 question', exact: true }).click();
  const prompt = page.getByTestId('agent-question');
  await expect(prompt).toBeFocused();
  await expect(prompt).toBeInViewport();
  await prompt.getByRole('button', { name: 'Preview at 0:21' }).click();
  const picture = prompt.getByRole('img', { name: 'Preview at 0:21' });
  await expect(picture).toBeInViewport();
  await expect.poll(() => picture.evaluate(img => (img as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
  await expect(prompt.getByRole('button', { name: 'Remove zoom' })).toBeInViewport();
  await expect(page.getByRole('dialog', { name: 'Agent' })).toBeVisible();
  await expect(box).toBeInViewport();
  if (shots) await page.screenshot({ path: `${shots}/phone.png`, animations: 'disabled' });
  await page.keyboard.press('Escape');
  await expect(box).toBeHidden();
});

test('a suggested edit fills the box without submitting or replacing a draft', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('rushes.autonomy', 'hands-off'));
  const sent: string[] = [];
  await page.route('**/api/takes/*/thread*', route => {
    if (route.request().method() === 'POST') sent.push(route.request().postData() ?? '');
    return route.fulfill({ json: { rushes_json: 1, command: 'thread', ok: true, data: { messages: [] }, warnings: [] } });
  });
  await page.goto('#/take/sample-take/talking-head/run');
  const box = page.getByLabel('Message to Rushes');
  const suggestion = page.getByRole('button', { name: /How did you place the captions|Why did you zoom in/ });
  const example = await suggestion.innerText();
  await suggestion.click();
  await expect(box).toBeFocused();
  await expect(box).toHaveValue(example);
  await expect(suggestion).toHaveCount(0);
  await box.fill('Keep the opening');
  await expect(page.getByText('Bigger captions')).toHaveCount(0);
  await expect(box).toHaveValue('Keep the opening');
  expect(sent).toEqual([]);
});

test('Review previews the decision in the main player on desktop and the sheet player on a phone', async ({ page }) => {
  await page.goto('#/take/sample-take/talking-head/review');
  await page.getByRole('tab', { name: 'Agent', exact: true }).click();
  const prompt = page.getByTestId('agent-question');
  await prompt.getByRole('button', { name: /Every sentence/ }).click();
  const preview = prompt.getByRole('button', { name: 'Preview at 0:21' });
  const main = page.locator('.viewer .stage video');
  await expect.poll(() => main.evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThan(0);
  await preview.click();
  await expect.poll(() => main.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeCloseTo(21, 0);
  await expect(page.getByText('Answering: Zoom')).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Agent, 1 question', exact: true }).click();
  await preview.click();
  const movie = prompt.locator('video');
  await expect(movie).toBeInViewport();
  await expect.poll(() => movie.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeCloseTo(21, 0);
  await expect(prompt.getByRole('button', { name: 'Keep zoom' })).toBeInViewport();
  await page.keyboard.press('Escape');
  await expect(movie).toHaveCount(0);
});
