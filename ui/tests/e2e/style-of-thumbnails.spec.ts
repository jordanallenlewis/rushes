import { expect, test, type Page } from '@playwright/test';

// "Use the style of thumbnails": choose the examples, answer what they do not share, save. The server's answers are stood in for here.
const PIXEL = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64');
const row = (id: string, more: object) => ({ id, part: 'Words', title: id, says: `It says ${id}.`, sure: 0.95, ask: false, at: [], seen: 'on 2 of 2', guess: 'a', pick: 'a', choices: [{ id: 'a', label: 'First' }, { id: 'b', label: 'Second' }], ...more });
const READ = {
  id: 't1', summary: 'At the bottom left.', not_read: ['Arrows'], cannot: [{ part: null, what: 'A plain background', instead: 'The picture stays.' }],
  rows: [row('place', {}), row('ink', { choices: [{ id: 'same', label: '#ffe000' }], guess: 'same', pick: 'same', custom: 'colour' }), row('case', { ask: true, sure: 0.5, pick: null })],
};
const ok = (data: unknown) => ({ json: { rushes_json: 1, command: 'profile suggest', ok: true, data, error: null, warnings: [] } });

async function ready(page: Page) {
  const sent: { sets: (string | null)[]; picture: Record<string, unknown>[]; save: Record<string, unknown>[] } = { sets: [], picture: [], save: [] };
  await page.route('**/api/contract', async (route) => {
    const r = await route.fetch(); const body = await r.json();
    body.data.serve.capabilities.thumbnail_style = true;
    await route.fulfill({ json: body });
  });
  await page.route('**/api/look/thumbnail**', (route) => { sent.sets.push(new URL(route.request().url()).searchParams.get('set')); return route.fulfill(ok(READ)); });
  await page.route('**/api/look/picture', (route) => { sent.picture.push(route.request().postDataJSON()); return route.fulfill(ok({ picture: PIXEL })); });
  await page.route('**/api/look/save', (route) => { sent.save.push(route.request().postDataJSON()); return route.fulfill(ok({ name: 'my-look', path: 'x', open: [], kept: [], locked: [] })); });
  await page.goto('#/profiles');
  await page.getByRole('button', { name: 'Use the style of thumbnails' }).click();
  return sent;
}
const box = (page: Page) => page.getByRole('dialog', { name: 'Use the style of thumbnails' });
const choose = (page: Page, n = 2) => page.getByLabel('Picture files').setInputFiles(Array.from({ length: n }, (_, i) => ({ name: `${i}.png`, mimeType: 'image/png', buffer: PNG })));

for (const [name, size] of [['wide', { width: 1600, height: 900 }], ['phone', { width: 390, height: 844 }]] as const) {
  test(`examples are read, answered and saved (${name})`, async ({ page }) => {
    await page.setViewportSize(size);
    const sent = await ready(page);
    await choose(page);
    await expect(page.getByTestId('thumbs-picture')).toBeVisible();
    expect(sent.sets).toEqual([null, 't1']); // the second one joins the set of the first
    await expect(box(page).getByText('Your 2 examples')).toBeVisible();
    await expect(box(page).getByText('1 open question: left as they are if you save now.')).toBeVisible();
    await box(page).getByRole('combobox', { name: 'case' }).selectOption('b');
    await expect(box(page).getByText('open question')).toHaveCount(0);
    await box(page).getByLabel('ink: another colour').fill('#112233');
    await expect.poll(() => sent.picture.at(-1)?.answers).toEqual({ case: 'b', ink: '#112233' });
    expect(await box(page).evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
    await box(page).getByLabel('Name').fill('My look');
    await box(page).getByRole('button', { name: 'Save as profile' }).click();
    await expect(box(page)).toHaveCount(0);
    expect(sent.save).toEqual([{ id: 't1', name: 'My look', extends: 'talking-head', answers: { case: 'b', ink: '#112233' } }]);
  });
}

test('a picture that cannot be read is named, more than twelve are cut, and Escape closes', async ({ page }) => {
  await ready(page);
  await page.route('**/api/look/thumbnail**', (route) => route.fulfill({ status: 400, json: { rushes_json: 1, command: 'profile suggest', ok: false, data: {}, warnings: [], error: { kind: 'usage', message: 'this is not a picture Rushes can read', fix: 'give a JPEG, PNG or WebP file' } } }));
  await choose(page, 13);
  await expect(box(page).getByText('0.png: This is not a picture Rushes can read.')).toBeVisible();
  await expect(box(page).getByText('Rushes reads 12 pictures at most.')).toBeVisible();
  await expect(box(page).getByText('12.png:')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(box(page)).toHaveCount(0);
});

test('more than twelve: the note stays when the picture is drawn, and goes with other examples', async ({ page }) => {
  await ready(page);
  await choose(page, 13);
  await expect(page.getByTestId('thumbs-picture')).toBeVisible();
  await expect(box(page).getByText('Your 12 examples')).toBeVisible();
  await box(page).getByRole('combobox', { name: 'case' }).selectOption('b'); // drawn once more
  await expect(page.locator('.frame[aria-busy="false"]')).toBeVisible();
  const note = box(page).getByText('Rushes reads 12 pictures at most. Only the first 12 were read.');
  await expect(note).toBeVisible();
  await box(page).getByRole('button', { name: 'Choose others' }).click();
  await expect(note).toHaveCount(0);
});

test('what the profile has locked is named beside the picture and after saving', async ({ page }) => {
  await ready(page);
  await page.route('**/api/look/picture', (route) => route.fulfill(ok({ picture: PIXEL, locked: ['Letters', 'Colour of the words'], shows: true })));
  await page.route('**/api/look/save', (route) => route.fulfill(ok({ name: 'talking-head', path: 'x', open: [], kept: [], locked: ['thumbnails.poster.font', 'thumbnails.poster.text_color'], locked_titles: ['Letters', 'Colour of the words'], shows: true })));
  await choose(page);
  await expect(page.getByTestId('thumbs-locked')).toHaveText('You locked these in this profile, so they stay as they are: Letters, Colour of the words.');
  await box(page).getByLabel('Name').fill('My look');
  await box(page).getByRole('button', { name: 'Save as profile' }).click();
  await expect(page.getByText('Locked, so not changed: Letters, Colour of the words.')).toBeVisible();
});

test('a locked kind of thumbnail is said before and after saving', async ({ page }) => {
  await ready(page);
  await page.route('**/api/look/picture', (route) => route.fulfill(ok({ picture: PIXEL, locked: ['Kind of thumbnail'], shows: false })));
  await page.route('**/api/look/save', (route) => route.fulfill(ok({ name: 'talking-head', path: 'x', open: [], kept: [], locked: ['thumbnails.style'], locked_titles: ['Kind of thumbnail'], shows: false })));
  await choose(page);
  await expect(box(page).getByText('what is locked keeps it so: this style will not show.')).toBeVisible();
  await box(page).getByLabel('Name').fill('My look');
  await box(page).getByRole('button', { name: 'Save as profile' }).click();
  await expect(page.getByText('so this style does not show.')).toBeVisible();
});
