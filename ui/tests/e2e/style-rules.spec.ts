import { expect, test, type Page } from '@playwright/test';

// The Style tab of a profile (#397): the rules one sentence each, seen, changed, switched off and undone; the look with
// its transitions and locks; history and export in a menu. The profile below stands in for the server's.
// SHOT=<path prefix> saves the pictures the page was checked with.
const shot = async (page: Page, name: string) => { if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-${name}.png` }); };
const px = { kind: 'number', min: 0.01, max: 0.2, whole: false, unit: 'px', scale: 1080, offset: 0, step: 1 };
const joins = { kind: 'join', max: 1, choices: [{ value: '', label: 'What suits the picture' }, { value: 'none', label: 'Straight cut' }, { value: 'dissolve', label: 'Dissolve' }] };
type Rule = { value: unknown; on: boolean; before: unknown };

async function serve(page: Page): Promise<unknown[]> {
  const sent: unknown[] = [];
  const rules: Record<string, Rule> = { 'captions.size': { value: 0.074074, on: true, before: null } };
  const locks = new Set<string>();
  const says = (key: string, v: unknown) => (key === 'captions.size' ? `Captions ${Math.round((v as number) * 1080)} px high` : `At cuts: ${(v as { style?: string }).style === 'none' ? 'a straight cut' : 'a dissolve'}`);
  const state = (key: string) => (locks.has(key) ? 'locked' : 'ai');
  const doc = () => ({
    profile: 'talking-head-copy', own: true, notes: 'big captions',
    rules: Object.entries(rules).map(([key, r]) => ({ key, label: key === 'captions.size' ? 'Caption size' : 'At cuts', says: says(key, r.value), value: r.value, on: r.on, else: 'Captions 84 px high', from: 'learned from your corrections', at: '2026-12-03', state: state(key), edit: key === 'captions.size' ? px : joins, undo: r.before === null ? 'This rule goes away' : says(key, r.before) })),
    settings: [
      { key: 'captions.size', label: 'Caption size', says: '', value: rules['captions.size']?.on ? rules['captions.size'].value : 0.078, state: state('captions.size'), edit: px },
      { key: 'transitions.cut', label: 'At cuts', says: 'At cuts: what suits the picture', value: rules['transitions.cut']?.value ?? {}, state: state('transitions.cut'), edit: joins },
    ],
  });
  await page.route('**/api/contract', async (route) => {
    const r = await route.fetch();
    const json = await r.json();
    Object.assign(json.data.serve.capabilities, { style: true, style_rules: true });
    await route.fulfill({ response: r, json });
  });
  const answer = (path: string, data: unknown) => page.route(path, (route) => route.fulfill({ json: { ok: true, data } }));
  await page.route('**/api/profiles', async (route) => {
    const r = await route.fetch(); const json = await r.json();
    json.data.push({ name: 'talking-head-copy', description: 'My own' });
    await route.fulfill({ response: r, json });
  });
  await answer('**/api/profiles/*/explain', [{ key: 'captions.size', label: 'Caption size', value: 0.074074, from: 'mine' }, { key: 'transitions.cut', label: 'At cuts', value: {}, from: 'base' }]);
  await answer('**/api/profiles/*/history', { profile: 'talking-head-copy', versions: [{ n: 1, file: 'x', at: '20261203T101500Z', reason: 'rules: set captions.size' }] });
  await answer('**/api/profiles/*/learn', {
    own: true, copy_name: 'x', takes: ['monday', 'tuesday', 'friday'], blocked_by_lock: [], rejected: [],
    rows: [{ key: 'captions.size', label: 'Caption size', says: 'Captions 64 px high instead of 80', current: 0.074, proposed: 0.0593, why: '', rule: 'profile', confidence: 1, evidence: { takes: ['monday', 'tuesday', 'friday'], decisions: [], of: 4 }, conflicts: [{ kind: 'notes', says: 'Your style notes ask for “big captions”.' }] }],
  });
  await answer('**/api/profiles/*/export', { file: 'mine.rushes-profile.toml', text: 'x', lock_file: 'mine.lock.json', lock: '{}', left_out: [{ key: 'style.notes', label: 'Style notes', why: 'yours' }] });
  await page.route('**/api/profiles/*/rules*', async (route) => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON() as Record<string, string[]> & { set?: Record<string, unknown> };
      sent.push(body);
      for (const [k, v] of Object.entries(body.set ?? {})) rules[k] = { value: v, on: true, before: rules[k]?.value ?? null };
      for (const k of body.off ?? []) rules[k].on = false;
      for (const k of body.on ?? []) rules[k].on = true;
      for (const k of body.lock ?? []) locks.add(k);
      for (const k of body.unlock ?? []) locks.delete(k);
      for (const k of body.undo ?? []) if (rules[k].before === null) delete rules[k]; else rules[k] = { value: rules[k].before, on: true, before: rules[k].value };
    }
    await route.fulfill({ json: { ok: true, data: doc() } });
  });
  return sent;
}
async function open(page: Page) {
  await page.goto('#/profiles/talking-head-copy');
  await page.getByRole('tab', { name: 'Style', exact: true }).click();
  await expect(page.getByTestId('style-rules')).toBeVisible();
}

test('a rule is seen as a sentence, switched off, changed in pixels and undone, by keyboard alone', async ({ page }) => {
  const sent = await serve(page);
  await open(page);
  const list = page.getByTestId('style-rules');
  await expect(list).toContainText('Learned from your corrections · 3 December 2026');
  await shot(page, 'open');
  expect(sent).toEqual([]); // looking changes nothing
  const off = list.getByRole('switch', { name: 'Captions 80 px high' });
  await off.focus();
  await page.keyboard.press('Space');
  await expect(off).not.toBeChecked();
  await expect(list).toContainText('now: Captions 84 px high');
  await page.keyboard.press('Space');
  await expect(off).toBeChecked();
  await list.getByRole('button', { name: 'Change: Captions 80 px high' }).press('Enter');
  const field = list.getByRole('spinbutton', { name: 'Caption size, px' });
  await field.fill('64');
  await field.press('Enter');
  await expect(list).toContainText('Captions 64 px high');
  await shot(page, 'changed');
  await page.getByRole('button', { name: 'Undo', exact: true }).press('Enter');
  await expect(list).toContainText('Captions 80 px high');
  expect(sent).toEqual([{ off: ['captions.size'] }, { on: ['captions.size'] }, { set: { 'captions.size': 0.059259 } }, { undo: ['captions.size'] }]);
});

test('transitions and locks are set in the look, and the menu holds history and export', async ({ page }) => {
  const sent = await serve(page);
  await open(page);
  await page.getByRole('combobox', { name: 'At cuts' }).selectOption('Straight cut');
  await expect(page.getByTestId('style-rules')).toContainText('At cuts: a straight cut');
  const lock = page.getByRole('button', { name: 'Lock At cuts' });
  await lock.click();
  await expect(lock).toHaveAttribute('aria-pressed', 'true');
  await expect(lock).toHaveText('Locked');
  expect(sent).toEqual([{ set: { 'transitions.cut': { style: 'none' } } }, { lock: ['transitions.cut'] }]);
  await expect(page.getByRole('button', { name: 'Go back to version 1' })).toBeHidden();
  await page.getByTestId('style-menu').locator('summary').click();
  await expect(page.getByRole('button', { name: 'Go back to version 1' })).toBeVisible();
  await expect(page.getByTestId('style-menu')).toContainText('Before: Caption size changed'); // never the key
  const files = Promise.all([page.waitForEvent('download')]);
  await page.getByRole('button', { name: /^Export/ }).click();
  expect((await files)[0].suggestedFilename()).toMatch(/^mine\./);
  await shot(page, 'menu');
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  test('the whole tab fits and can be touched', async ({ page }) => {
    await serve(page);
    await open(page);
    await shot(page, 'phone');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    for (const b of await page.getByTestId('style-rules').getByRole('button').all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  });
});
