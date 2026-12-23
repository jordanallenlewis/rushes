import { expect, test } from '@playwright/test';

test('ask, change, reload, undo, answer and open the phone sheet', async ({ page }) => {
  const messages: {id: string; from: string; text: string; at: string; undoable?: boolean}[] = [];
  await page.route('**/api/takes/*/thread*', async route => {
    const request = route.request();
    let data: object = { messages };
    if (request.method() === 'POST') {
      const { mode, text, undo } = request.postDataJSON();
      const at = new Date().toISOString();
      const message = { id: 'm' + (messages.length + 1), from: 'you', text, at };
      if (undo) messages.find(m => m.id === undo)!.undoable = false;
      const reply = { id: 'm' + (messages.length + 2), from: 'rushes', at,
        text: mode === 'ask' ? 'The opening introduces the topic.' : mode === 'undo' ? 'Undone.' : 'Removed the music.',
        ...(mode === 'change' ? { status: 'applied', undoable: true } : {}) };
      messages.push(message, reply);
      data = { message, reply, run: null };
    }
    await route.fulfill({ json: { rushes_json: 1, command: 'thread', ok: true, data, warnings: [] } });
  });
  await page.goto('#/take/sample-take/talking-head/run');
  const box = page.getByLabel('Message to Rushes');
  await box.fill('Why this opening?');
  await box.press('Enter');
  await expect(page.getByText('The opening introduces the topic.')).toBeVisible();
  await box.fill('No music');
  await box.press('Enter');
  const confirm = page.getByRole('button', { name: 'Make change' });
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
  await page.getByLabel('How often to ask').selectOption('hands-on');
  // a question is a message with its choices; an answer in other words goes through the one box
  await page.getByTestId('agent-question').first().getByRole('button', { name: 'Something else…' }).click();
  await expect(box).toHaveAttribute('placeholder', 'Your answer');
  await box.fill('Just the introduction');
  await box.press('Enter');
  await expect(page.getByText(/You answered: Just the introduction/)).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Agent', exact: true }).click();
  await expect(page.getByRole('dialog', { name: 'Agent' })).toBeVisible();
  await expect(box).toBeInViewport();
  if (shots) await page.screenshot({ path: `${shots}/phone.png`, animations: 'disabled' });
  await page.keyboard.press('Escape');
  await expect(box).toBeHidden();
});
