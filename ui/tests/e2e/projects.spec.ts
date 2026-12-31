import { expect, test } from '@playwright/test';

// Projects (#256, #257) on a mock of their own: names from the video's title, rename, delete (one, several, from the
// studio) with undo. Each test leaves the listing as it found it.
const TITLE = 'Welcome to the sample take';

test('a project is named after its video and a rename sticks everywhere', async ({ page }) => {
  await page.goto('');
  const card = page.locator('[data-take="sample-take"]');
  await expect(card.getByRole('heading', { level: 2 })).toHaveText(TITLE);
  await expect(card).toContainText('sample-take'); // the take id stays visible
  await expect(page).toHaveTitle('Projects · Rushes');
  await card.getByRole('button', { name: `More for ${TITLE}` }).click();
  await page.getByRole('menuitem', { name: 'Rename' }).click();
  const dialog = page.getByRole('dialog', { name: 'Rename project' });
  await dialog.getByRole('textbox').fill('  Team   demo ');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(card.getByRole('heading', { level: 2 })).toHaveText('Team demo');
  await page.reload();
  await expect(card.getByRole('heading', { level: 2 })).toHaveText('Team demo');
  await page.goto('#/take/sample-take/talking-head/run');
  await expect(page.getByTestId('project-name')).toHaveText('Team demo');
  await expect(page).toHaveTitle('Team demo · Rushes');
  await page.getByRole('button', { name: /^Run: Talking head/i }).click();
  await expect(page.getByRole('option').filter({ hasText: 'Team demo' })).toContainText('Talking head');
  await page.keyboard.press('Escape');
  // back to the video's title
  await page.getByRole('button', { name: /^More/ }).click();
  await page.getByRole('menuitem', { name: 'Rename project' }).click();
  await page.getByRole('dialog', { name: 'Rename project' }).getByRole('button', { name: "Use the video's title" }).click();
  await expect(page.getByTestId('project-name')).toHaveText(TITLE);
});

test('a run without a title yet shows the take name, marked untitled', async ({ page }) => {
  await page.goto('#/take/sample-take/screen-tutorial/run');
  await expect(page.getByTestId('project-name')).toHaveText('sample-take');
  await expect(page.locator('.crumb')).toContainText('Untitled');
});

test('a project that is left alone says why and what to do, as a card and as a row', async ({ page }) => {
  const note = 'Its _rushes folder is a link to another folder. Your work there is untouched.';
  await page.route('**/api/takes', async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    for (const t of body.data) if (t.take === 'sample-take') t.note = note;
    await route.fulfill({ response, json: body });
  });
  await page.goto('');
  await expect(page.getByTestId('project-note')).toHaveText(note); // on this one only
  await expect(page.locator('[data-take="sample-take"]').getByTestId('project-note')).toBeVisible();
  await page.getByRole('button', { name: 'List', exact: true }).click();
  await expect(page.locator('[data-layout="list"] [data-take="sample-take"]').getByTestId('project-note')).toBeVisible();
});

test('delete one project from its menu, with the space it frees, and undo', async ({ page }) => {
  await page.goto('');
  const card = page.locator('[data-take="sample-take"]');
  await card.getByRole('button', { name: `More for ${TITLE}` }).click();
  await page.getByRole('menuitem', { name: /^Delete/ }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toContainText(`Delete ${TITLE}?`);
  await expect(dialog).toContainText(TITLE);
  await expect(dialog.getByTestId('delete-frees')).toContainText(/Frees \d/);
  await expect(dialog).toContainText('The footage is kept. You can undo this for 7 days.');
  await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await dialog.getByRole('button', { name: 'Delete project and its 2 edits' }).click();
  await expect(page.getByRole('status').filter({ hasText: `Deleted ${TITLE}` })).toBeVisible();
  await expect(page.locator('details.trash summary')).toContainText('Recently deleted');
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Restored the project' })).toBeVisible();
  await expect(card.getByRole('heading', { level: 2 })).toHaveText(TITLE);
  await expect(page.locator('details.trash')).toHaveCount(0);
});

test('select several projects and delete them; restore from Recently deleted', async ({ page }) => {
  await page.goto('');
  await page.getByRole('button', { name: 'List options' }).click();
  await page.getByRole('menuitem', { name: 'Select' }).click();
  await expect(page.getByRole('checkbox', { name: 'Select obs-take' })).toBeDisabled(); // nothing has run there
  await page.getByRole('checkbox', { name: `Select ${TITLE}` }).check();
  const bar = page.getByRole('region', { name: 'Selected projects' });
  await expect(bar).toContainText('1 selected');
  await bar.getByRole('button', { name: /Delete/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Delete project and its 2 edits' }).click();
  await expect(bar).toHaveCount(0);
  const trash = page.locator('details.trash');
  await trash.locator('summary').click();
  await expect(trash.getByRole('listitem')).toHaveCount(2);
  await expect(trash).toContainText('removed in 6 days');
  await trash.getByRole('button', { name: 'Restore' }).first().click();
  await trash.getByRole('button', { name: 'Restore' }).first().click();
  await expect(trash).toHaveCount(0);
  await expect(page.locator('[data-take="sample-take"]').getByRole('heading', { level: 2 })).toHaveText(TITLE);
});

test('remove a take from the list without deleting anything, filter Hidden, bring it back', async ({ page }) => {
  await page.goto('');
  const card = page.locator('[data-take="sample-take"]');
  await card.getByRole('button', { name: `More for ${TITLE}` }).click();
  await page.getByRole('menuitem', { name: 'Remove from list' }).click();
  await expect(page.getByRole('status').filter({ hasText: `Removed ${TITLE} from the list` })).toBeVisible();
  await expect(card).toHaveCount(0);
  await page.getByRole('button', { name: /^Hidden/ }).click();
  await expect(card).toBeVisible();
  await card.getByRole('button', { name: `More for ${TITLE}` }).click();
  await page.getByRole('menuitem', { name: 'Show in list' }).click();
  await expect(page.getByRole('button', { name: /^Hidden/ })).toHaveCount(0);
  await expect(card).toBeVisible();
});

test('delete with "also remove from the list" hides the card; Undo brings runs and card back', async ({ page }) => {
  await page.goto('');
  const card = page.locator('[data-take="sample-take"]');
  await card.getByRole('button', { name: `More for ${TITLE}` }).click();
  await page.getByRole('menuitem', { name: /^Delete/ }).click();
  const dialog = page.getByRole('alertdialog');
  await dialog.getByRole('checkbox', { name: /Also remove from the project list/ }).check();
  await dialog.getByRole('button', { name: 'Delete project and its 2 edits' }).click();
  await expect(card).toHaveCount(0);
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Restored the project' })).toBeVisible();
  await expect(card.getByRole('heading', { level: 2 })).toHaveText(TITLE);
});

test('delete from the studio goes back to the list; a running project cannot be deleted', async ({ page }) => {
  await page.goto('#/take/sample-take/screen-tutorial/run');
  await page.getByRole('button', { name: /^More/ }).click();
  await page.getByRole('menuitem', { name: 'Delete project…' }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toContainText('Delete sample-take?');
  await dialog.getByRole('button', { name: 'Delete project' }).click();
  await expect(page).toHaveURL(/#\/$/);
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Restored the project' })).toBeVisible();
  const r = await page.request.post('api/takes/sample-take/run', { headers: { Authorization: 'Bearer e2e' }, data: { profile: 'talking-head' } });
  expect(r.ok()).toBe(true);
  const del = await page.request.post('api/takes/sample-take/delete', { headers: { Authorization: 'Bearer e2e' }, data: { profiles: ['talking-head'] } });
  expect(del.status()).toBe(409);
  const id = (await r.json()).data.run_id;
  await page.request.post(`api/runs/${id}/cancel`, { headers: { Authorization: 'Bearer e2e' } });
});
