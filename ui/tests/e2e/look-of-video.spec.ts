import { expect, test, type Page } from '@playwright/test';

// "Use the look of a video" (#1049): choose, answer what could not be read, save. The server's answers are stood in for here.
const PIXEL = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';
const row = (id: string, more: object) => ({ id, part: 'Words', title: id, says: `It says ${id}.`, sure: 0.95, ask: false, at: [3.2], seen: '8 phrases', guess: 'a', pick: 'a', choices: [{ id: 'a', label: 'First' }, { id: 'b', label: 'Second' }], ...more });
const READ = {
  id: 'k1', summary: 'The words stand on one line.', not_read: ['Who is in the picture'], cannot: [{ part: null, what: 'Black bars', instead: 'The picture fills the frame.' }],
  rows: [row('letters', {}), row('ink', { choices: [{ id: 'same', label: '#7cddfb' }], guess: 'same', pick: 'same', custom: 'colour' }), row('hits', { ask: true, sure: 0.4, pick: null })],
};
const ok = (data: unknown) => ({ json: { rushes_json: 1, command: 'profile suggest', ok: true, data, error: null, warnings: [] } });

async function ready(page: Page) {
  const sent: { picture: Record<string, unknown>[]; save: Record<string, unknown>[] } = { picture: [], save: [] };
  await page.route('**/api/contract', async (route) => {
    const r = await route.fetch(); const body = await r.json();
    body.data.serve.capabilities.look = true;
    await route.fulfill({ json: body });
  });
  await page.route('**/api/look/video/**', (route) => route.fulfill(ok(READ)));
  await page.route('**/api/look/picture', (route) => { sent.picture.push(route.request().postDataJSON()); return route.fulfill(ok({ picture: PIXEL })); });
  await page.route('**/api/look/save', (route) => { sent.save.push(route.request().postDataJSON()); return route.fulfill(ok({ name: 'my-look', path: 'x', open: [], kept: [], brand: ['Letters', 'Second colour'] })); });
  await page.goto('#/profiles');
  await page.getByRole('button', { name: 'Use the look of a video' }).click();
  return sent;
}
const box = (page: Page) => page.getByRole('dialog', { name: 'Use the look of a video' });
const choose = (page: Page) => page.getByLabel('Video file').setInputFiles({ name: 'film.mp4', mimeType: 'video/mp4', buffer: Buffer.from('x') });

for (const [name, size] of [['wide', { width: 1600, height: 900 }], ['phone', { width: 390, height: 844 }]] as const) {
  test(`a look is read, answered and saved (${name})`, async ({ page }) => {
    await page.setViewportSize(size);
    const sent = await ready(page);
    await choose(page);
    await expect(page.getByTestId('look-picture')).toBeVisible();
    await expect(box(page).getByText('Rushes is not sure. What do you see?')).toBeVisible();
    await expect(box(page).getByText('1 open question: left as they are if you save now.')).toBeVisible();
    await box(page).getByRole('combobox', { name: 'hits' }).selectOption('b');
    await expect(box(page).getByText('open question')).toHaveCount(0);
    await box(page).getByLabel('ink: another colour').fill('#112233');
    await expect.poll(() => sent.picture.at(-1)?.answers).toEqual({ hits: 'b', ink: '#112233' });
    expect(await box(page).evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
    await box(page).getByLabel('Name').fill('My look');
    await box(page).getByRole('button', { name: 'Save as profile' }).click();
    await expect(box(page)).toHaveCount(0);
    await expect(page.getByTestId('profile-status')).toContainText('The brand file sets Letters and Second colour.');
    expect(sent.save).toEqual([{ id: 'k1', name: 'My look', extends: 'talking-head', answers: { hits: 'b', ink: '#112233' } }]);
  });
}

test('a video that cannot be read says so, and the dialog closes with Escape', async ({ page }) => {
  await ready(page);
  await page.route('**/api/look/video/**', (route) => route.fulfill({ status: 400, json: { rushes_json: 1, command: 'profile suggest', ok: false, data: {}, warnings: [], error: { kind: 'usage', message: 'film.mp4 cannot be read as a video', fix: 'use a finished video file' } } }));
  await choose(page);
  await expect(box(page).getByRole('alert')).toContainText('cannot be read as a video');
  await page.keyboard.press('Escape');
  await expect(box(page)).toHaveCount(0);
});
