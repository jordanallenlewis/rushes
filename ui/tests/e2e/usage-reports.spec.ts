import { expect, test, type Page } from '@playwright/test';

// A mock of its own (playwright.config.ts) that says somebody collects reports. The tests run in this order.
const sheetOf = (page: Page) => page.getByRole('dialog', { name: 'Usage reports' });
const SWITCH = 'Send anonymous usage reports';
const status = (page: Page) => page.evaluate(async () => (await (await fetch('api/telemetry')).json()).data);
const wide = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
const press = async (page: Page, key: string, on: () => Promise<boolean>) => { for (let i = 0; i < 40 && !(await on()); i++) await page.keyboard.press(key); };

test('after an update the notice opens once, and leaving it decides nothing', async ({ page }) => {
  await page.goto('');
  await expect(sheetOf(page)).toBeVisible();
  await expect(page).toHaveURL(/#\/setup\/reports$/);
  await expect(sheetOf(page).getByRole('heading', { level: 2 })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(sheetOf(page)).toBeHidden();
  expect(await status(page)).toMatchObject({ sending: false, notice_due: true, id: null });
  await page.reload();
  await expect(page.getByRole('button', { name: 'New project' }).first()).toBeVisible();
  await expect(sheetOf(page)).toBeHidden();
});

test('the whole step works with the keyboard and at phone width', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 740 });
  await page.goto('#/setup/reports');
  const sheet = sheetOf(page);
  await expect(sheet).toBeVisible();
  const focused = (name: string) => () => page.evaluate((n) => (document.activeElement?.getAttribute('aria-labelledby') === n || document.activeElement?.textContent?.trim() === n), name);
  await press(page, 'Tab', focused('Show exactly what'));
  await page.keyboard.press('Enter');
  await expect(sheet.getByLabel('The text of the report')).toContainText('"schema":"rushes.telemetry/1"');
  expect(await wide(page)).toBeLessThanOrEqual(0);
  await press(page, 'Shift+Tab', focused('ur-send'));
  await page.keyboard.press('Space');
  await expect(sheet.getByRole('switch', { name: SWITCH })).toHaveAttribute('aria-checked', 'false');
  expect((await status(page)).notice_due).toBe(true); // nothing is saved before Continue
  await press(page, 'Tab', focused('Continue'));
  await page.keyboard.press('Enter');
  await expect(sheet).toBeHidden();
  expect(await status(page)).toMatchObject({ enabled: false, sending: false, notice_due: false, id: null });
});

test('the settings switch them on, show the text, replace the id and switch them off at once', async ({ page }) => {
  for (const width of [1600, 375]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('#/settings');
    const block = page.getByRole('region', { name: 'Usage reports' });
    const sw = block.getByRole('switch', { name: SWITCH });
    await expect(sw).toHaveAttribute('aria-checked', 'false');
    await expect(sw).toBeEnabled();
    await sw.focus();
    await page.keyboard.press('Space');
    await expect(sw).toHaveAttribute('aria-checked', 'true');
    const first = await status(page);
    expect(first.sending).toBe(true);
    await block.getByRole('button', { name: 'Show exactly what' }).press('Enter');
    await expect(block.getByLabel('The text of the report')).toContainText(first.id);
    await block.getByRole('button', { name: 'Reset id' }).press('Enter');
    await expect(block.getByLabel('The text of the report')).not.toContainText(first.id);
    expect(await wide(page)).toBeLessThanOrEqual(0);
    await sw.press('Space');
    await expect(sw).toHaveAttribute('aria-checked', 'false');
    expect(await status(page)).toMatchObject({ enabled: false, sending: false, id: null });
  }
});

test('the first setup has the step before the footage, and the switch starts with the choice', async ({ page }) => {
  await page.goto('#/setup');
  const sheet = page.getByRole('dialog', { name: 'Set up Rushes' });
  const steps = sheet.getByRole('navigation', { name: 'Setup steps' });
  await expect(steps.getByRole('listitem')).toHaveCount(4);
  await steps.getByRole('button', { name: 'Reports' }).click();
  await expect(sheet.getByRole('switch', { name: SWITCH })).toHaveAttribute('aria-checked', 'false'); // switched off before
  await page.setViewportSize({ width: 375, height: 740 });
  await sheet.getByRole('button', { name: 'Show exactly what' }).click();
  expect(await sheet.evaluate((e) => [e, ...e.querySelectorAll('nav, .body')].every((x) => x.scrollWidth <= x.clientWidth))).toBe(true); // four steps fit a phone
  await sheet.getByRole('switch', { name: SWITCH }).click();
  await sheet.getByRole('button', { name: 'Continue' }).click();
  await expect(sheet.getByRole('heading', { level: 2 })).toHaveText('Add your footage');
  expect((await status(page)).sending).toBe(true);
});
