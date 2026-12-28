import { expect, test, type Page, type Request } from '@playwright/test';
import { drawn, faint } from './util';

// The profile editor, against a mock of its own: these tests save profiles, and every profile picker lists them.

test.use({ viewport: { width: 1600, height: 900 } });

const list = (page: Page) => page.getByRole('navigation', { name: 'Profiles' });
const entry = (page: Page, id: string) => page.locator(`[data-profile="${id}"]`);
const style = (page: Page) => page.getByRole('complementary', { name: 'Style' });
const macro = (page: Page, id: string) => page.locator(`[data-macro="${id}"]`);
const slider = (page: Page, label: string) => style(page).getByRole('slider', { name: label, exact: true });
const word = (page: Page, id: string) => macro(page, id).getByTestId('macro-word');
const status = (page: Page) => page.getByTestId('profile-status');
const dialog = (page: Page) => page.getByRole('dialog', { name: 'Save profile as' });
const names = (page: Page) => page.evaluate(() => fetch('api/profiles').then((r) => r.json()).then((b: { data: { name: string }[] }) => b.data.map((p) => p.name)));
/** An older serve: the same contract without some capabilities. */
const without = (page: Page, ...caps: string[]) =>
  page.route('**/api/contract', async (route) => {
    const r = await route.fetch();
    const body = await r.json();
    for (const c of caps) body.data.serve.capabilities[c] = false;
    await route.fulfill({ json: body });
  });
const open = async (page: Page, id = '') => {
  await page.goto(`#/profiles${id ? `/${id}` : ''}`);
  await expect(list(page)).toBeVisible();
};
const duplicate = async (page: Page, id: string) => {
  await open(page, id);
  await page.getByRole('button', { name: 'Duplicate to edit' }).click();
  await expect(status(page)).toContainText('Not saved yet');
};
const saveAs = async (page: Page, name: string, button: 'Save' | 'Replace' = 'Save') => {
  await page.getByRole('button', { name: 'Save as…' }).click();
  await dialog(page).getByLabel('Name').fill(name);
  await dialog(page).getByRole('button', { name: button, exact: true }).click();
  await expect(dialog(page)).toBeHidden();
};

test('the built-in profiles are listed and are never changed in place', async ({ page }) => {
  const saves: Request[] = [];
  page.on('request', (r) => { if (r.url().includes('/api/profile/save')) saves.push(r); });
  await open(page);
  await expect(list(page).getByRole('list', { name: 'Built in' }).getByRole('button')).toHaveText(['Talking head', 'Screen tutorial', 'Podcast', 'Vlog', 'Gameplay', 'Short vertical']);
  await expect(entry(page, 'talking-head').getByRole('button')).toHaveAttribute('aria-current', 'true');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Talking head');
  // nothing of a built-in profile can be moved, typed or saved: its one action makes a copy
  for (const label of ['Pacing', 'Camera motion', 'Captions', 'Look', 'Room sound', 'Graphics']) await expect(slider(page, label)).toBeDisabled();
  await expect(word(page, 'pacing')).toHaveText('As built in');
  await expect(page.getByRole('button', { name: 'Save as…' })).toHaveCount(0);
  await expect(page.getByRole('tab')).toHaveCount(0);
  await expect(page.locator('#app .btn.primary:visible')).toHaveText(['Duplicate to edit']);
  await expect(status(page)).toContainText('Built in. Duplicate it to change it.');

  const before = await names(page);
  await list(page).getByRole('button', { name: 'Vlog' }).click();
  await page.getByRole('button', { name: 'Duplicate to edit' }).click();
  await expect(page).toHaveURL(/#\/profiles\/new%3A1$/);
  await expect(list(page).getByRole('list', { name: 'Yours' }).getByRole('button')).toHaveText(/^Vlog copy\s*Not saved$/);
  await expect(page.getByTestId('profile-crumb')).toHaveText('Vlog copy');
  await expect(slider(page, 'Pacing')).toBeEnabled();
  await slider(page, 'Pacing').press('ArrowRight');
  await expect(word(page, 'pacing')).toHaveText('Tight');
  // the copy changed; the built-in profile did not, and nothing was sent to be saved
  await entry(page, 'vlog').getByRole('button').click();
  await expect(word(page, 'pacing')).toHaveText('As built in');
  expect(saves).toHaveLength(0);
  expect(await names(page)).toEqual(before);

  // a built-in profile's name is refused in the dialog, and by the server if it is asked anyway
  await list(page).getByRole('button', { name: /^Vlog copy/ }).click();
  await page.getByRole('button', { name: 'Save as…' }).click();
  await dialog(page).getByLabel('Name').fill('Vlog');
  await expect(dialog(page).getByRole('status')).toContainText('built-in profile’s name');
  await expect(dialog(page).getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
  await page.keyboard.press('Enter');
  expect(saves).toHaveLength(0);
  const refused = await page.evaluate(() => fetch('api/profile/save', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ answers: { name: 'Vlog', base_profile: 'vlog' }, overwrite: true }) }).then((r) => r.status));
  expect(refused).toBe(409);
  await page.keyboard.press('Escape');
  await expect(dialog(page)).toBeHidden();
  await expect(page.getByRole('button', { name: 'Save as…' })).toBeFocused();
  // discarding the copy saves nothing either
  await page.getByRole('button', { name: 'Discard' }).click();
  await expect(list(page).getByText('None yet.')).toBeVisible();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Vlog');
  expect(await names(page)).toEqual(before);
});

test('moving a slider writes the keys the profile builder writes', async ({ page }) => {
  await duplicate(page, 'talking-head');
  await slider(page, 'Pacing').press('ArrowRight');
  await slider(page, 'Captions').press('End');
  await slider(page, 'Room sound').press('Home');
  await expect(word(page, 'captions')).toHaveText('Highlighted');
  await expect(word(page, 'sound')).toHaveText('Off');
  await page.getByRole('tab', { name: 'File' }).click();
  const file = page.getByTestId('profile-file');
  await expect(file).toContainText('extends = "builtin:talking-head"');
  await expect(file).toContainText('[cut]\nmax_pause = 0.5\npre_roll = 0.15\npost_roll = 0.2\nmax_cuts_per_min = 20');
  await expect(file).toContainText('[captions]\nhighlight = "both"');
  await expect(file).toContainText('[sound]\nambience = "none"');
  // the same text the builder gives for these answers (what `rushes profile new --json` prints)
  const built = await page.evaluate(() => fetch('api/profile/draft', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ answers: { name: 'Talking head copy', base_profile: 'talking-head', render_width: 1920, render_height: 1080, accent_colour: '', pacing: 'tight', caption_style: 'clean', caption_highlight: 'both', ambience: false } }) }).then((r) => r.json()).then((b: { data: { toml: string } }) => b.data.toml));
  expect(await file.textContent()).toBe(built);

  // a slider with keys of its own sends them beside the answers, and they land in their sections
  await slider(page, 'Camera motion').press('End');
  await slider(page, 'Graphics').press('Home');
  await expect(word(page, 'camera')).toHaveText('Lively');
  await expect(file).toContainText('[moves]\nstyle = "energetic"');
  await expect(file).toContainText('[graphics]\nenabled = false');
  const sent = page.waitForRequest((r) => r.url().includes('/api/profile/save'));
  await saveAs(page, 'Parity check');
  const body = (await sent).postDataJSON() as { answers: Record<string, unknown>; set: Record<string, unknown>; overwrite: boolean };
  expect(body.answers).toMatchObject({ name: 'Parity check', base_profile: 'talking-head', pacing: 'tight', caption_style: 'clean', caption_highlight: 'both', ambience: false });
  expect(body.set).toEqual({ 'moves.style': 'energetic', 'graphics.enabled': false });
  expect(body.overwrite).toBe(false);
  await expect(status(page)).toContainText('Saved as parity-check');
  await expect(entry(page, 'parity-check').getByRole('button')).toHaveText('Parity check');
});

test('each slider shows its keys on demand, and a key can be typed', async ({ page }) => {
  await duplicate(page, 'vlog');
  const keys = style(page).getByRole('switch', { name: /^Show keys/ });
  if ((await keys.getAttribute('aria-checked')) === 'true') await keys.click();
  await expect(style(page).getByTestId('macro-keys')).toHaveCount(0);
  await keys.press('Space');
  await expect(style(page).getByTestId('macro-keys')).toHaveCount(6);
  const pacing = style(page).getByRole('group', { name: 'Keys of Pacing' });
  await expect(word(page, 'pacing')).toHaveText('Custom');
  await expect(pacing.getByLabel('cut.max_cuts_per_min')).toHaveValue('12');
  await expect(pacing.locator('[data-key]')).toHaveCount(4);
  await expect(pacing.getByLabel('cut.max_pause')).toHaveValue('1.1');
  await slider(page, 'Pacing').press('Home');
  await expect(pacing.getByLabel('cut.max_pause')).toHaveValue('1.1');
  await expect(pacing.getByLabel('cut.max_cuts_per_min')).toHaveValue('8');
  // a slider nobody moved leaves its keys to the base profile
  const camera = style(page).getByRole('group', { name: 'Keys of Camera motion' });
  await expect(word(page, 'camera')).toHaveText('As the base');
  await expect(camera.getByLabel('moves.style')).toHaveValue('');
  await slider(page, 'Camera motion').press('Enter');
  await expect(word(page, 'camera')).toHaveText('Gentle');
  await expect(camera.getByLabel('moves.style')).toHaveValue('subtle');
  await macro(page, 'camera').getByRole('button', { name: 'Reset Camera motion' }).click();
  await expect(word(page, 'camera')).toHaveText('As the base');

  // a typed value is written as typed, the slider says so, and Reset goes back to the stop
  await pacing.getByLabel('cut.max_pause').fill('0.9');
  await pacing.getByLabel('cut.max_pause').press('Tab');
  await expect(word(page, 'pacing')).toHaveText('Custom');
  await page.getByRole('tab', { name: 'File' }).click();
  await expect(page.getByTestId('profile-file')).toContainText('max_pause = 0.9');
  await macro(page, 'pacing').getByRole('button', { name: 'Reset Pacing' }).click();
  await expect(word(page, 'pacing')).toHaveText('Relaxed');
  await expect(pacing.getByLabel('cut.max_pause')).toHaveValue('1.1');

  // the key names can be turned off; each field keeps its key as its name
  await style(page).getByRole('switch', { name: 'Key names' }).click();
  await expect(pacing.locator('label')).toHaveCount(0);
  await expect(pacing.getByLabel('cut.max_pause')).toHaveValue('1.1');
  await style(page).getByRole('switch', { name: 'Key names' }).click();
  // a built-in profile names its keys too, without values to type
  await entry(page, 'gameplay').getByRole('button').click();
  await expect(style(page).getByRole('group', { name: 'Keys of Look' }).locator('[data-key]')).toHaveCount(5);
  await expect(style(page).getByRole('group', { name: 'Keys of Look' }).getByRole('spinbutton')).toHaveCount(0);
  await keys.click();
  await expect(style(page).getByTestId('macro-keys')).toHaveCount(0);
});

test('the sample renders again after a change, with its progress shown until it is there', async ({ page }) => {
  await duplicate(page, 'talking-head');
  const sample = page.getByTestId('profile-sample');
  const said = page.getByTestId('sample-status');
  await page.getByRole('button', { name: 'Save as…' }).focus(); // away from the list, so the status line is the sample's
  await list(page).getByRole('button', { name: /^Talking head copy/ }).click();
  await expect(said).toContainText('draft quality · rendered in 1.5 s');
  await expect(page.getByRole('slider', { name: 'Before / after wipe' })).toBeVisible();
  const first = await sample.getAttribute('data-preview');

  const started = Date.now();
  await slider(page, 'Look').press('End');
  const line = page.getByRole('progressbar', { name: 'Rendering the sample' });
  await expect(line).toBeVisible({ timeout: 1000 });
  await expect(said).toHaveText('Rendering the sample, about 1.5 s…');
  await expect(page.locator('#pf-stage')).toHaveAttribute('aria-busy', 'true');
  // the picture before stays until the new one is there
  await expect(page.getByRole('slider', { name: 'Before / after wipe' })).toBeVisible();
  await expect.poll(async () => Number(await line.getAttribute('aria-valuenow').catch(() => '100')), { timeout: 3000 }).toBeGreaterThan(20);
  await expect(line).toBeHidden({ timeout: 4000 });
  // the mock's draft render takes 1.5 s; with the wait before asking and the polling it is there well within 3.5 s
  expect(Date.now() - started).toBeLessThan(3500);
  await expect(said).toContainText('rendered in 1.5 s');
  expect(await sample.getAttribute('data-preview')).not.toBe(first);
  await expect(sample.locator('[data-stage="bokeh"]')).toBeVisible();
  await expect(page.locator('#pf-stage')).toHaveAttribute('aria-busy', 'false');
});

test('build from questions: the answers and the sliders are one profile, and saving is asked for', async ({ page }) => {
  await open(page);
  await page.getByRole('button', { name: 'Build from questions' }).click();
  await expect(page.getByRole('tab', { name: 'Questions' })).toHaveAttribute('aria-selected', 'true');
  const form = page.getByRole('form', { name: 'The profile builder’s questions' });
  await expect(form.locator('[data-question]')).toHaveCount(19);
  await expect(form.getByLabel('Profile name', { exact: true })).toHaveValue('My Channel');
  await form.getByLabel('Profile name', { exact: true }).fill('Field Notes');
  await form.getByLabel('Profile name', { exact: true }).press('Tab');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Field Notes');
  await form.getByLabel('Base profile', { exact: true }).selectOption('screen-tutorial');
  await form.getByLabel('Pacing', { exact: true }).selectOption('tight');
  await expect(word(page, 'pacing')).toHaveText('Tight');
  await slider(page, 'Room sound').press('Home');
  await expect(form.getByRole('switch', { name: 'Room ambience' })).toHaveAttribute('aria-checked', 'false');
  // a wrong answer is said in the builder's own words, and nothing is saved meanwhile
  await form.getByLabel('Accent colour', { exact: true }).fill('yellow');
  await form.getByLabel('Accent colour', { exact: true }).press('Tab');
  await expect(status(page)).toContainText('Accent colour must be written as #RRGGBB');
  await form.getByLabel('Accent colour', { exact: true }).fill('#3366ff');
  await form.getByLabel('Accent colour', { exact: true }).press('Tab');
  await expect(status(page)).toContainText('Not saved yet');
  expect(await names(page)).not.toContain('field-notes');

  await page.keyboard.press('Control+s');
  await expect(dialog(page)).toBeVisible();
  await expect(dialog(page).getByLabel('Name')).toBeFocused();
  await expect(dialog(page).getByLabel('Name')).toHaveValue('Field Notes');
  await expect(dialog(page).getByRole('status')).toHaveText('Saved as field-notes.toml');
  await expect(page.locator('#app .btn.primary:visible')).toHaveCount(1);
  await page.keyboard.press('Enter');
  await expect(dialog(page)).toBeHidden();
  await expect(status(page)).toContainText('Saved as field-notes');
  expect(await names(page)).toContain('field-notes');
  await expect(page).toHaveURL(/#\/profiles\/field-notes$/);

  // it can be edited again after a reload; a change is marked and can be taken back
  await page.reload();
  await expect(entry(page, 'field-notes').getByRole('button')).toHaveText('Field Notes');
  await expect(word(page, 'pacing')).toHaveText('Tight');
  await expect(status(page)).toContainText('Saved');
  await expect(page.getByRole('button', { name: 'Revert' })).toBeDisabled();
  await slider(page, 'Pacing').press('Home');
  await expect(status(page)).toContainText('Changed, not saved');
  await expect(entry(page, 'field-notes')).toContainText('Changed');
  // leaving the screen keeps the change and saves nothing
  await page.goto('#/');
  await page.goto('#/profiles/field-notes');
  await expect(word(page, 'pacing')).toHaveText('Relaxed');
  await page.getByRole('button', { name: 'Revert' }).click();
  await expect(word(page, 'pacing')).toHaveText('Tight');
  await expect(status(page)).toContainText('Saved');
  // saving under the name it has says that it replaces the file
  await slider(page, 'Pacing').press('Home');
  await page.getByRole('button', { name: 'Save as…' }).click();
  await expect(dialog(page).getByRole('status')).toContainText('A profile named field-notes exists. Saving replaces it.');
  const sent = page.waitForRequest((r) => r.url().includes('/api/profile/save'));
  await dialog(page).getByRole('button', { name: 'Replace', exact: true }).click();
  expect(((await sent).postDataJSON() as { overwrite: boolean }).overwrite).toBe(true);
  await expect(status(page)).toContainText('Saved as field-notes');
  await expect(word(page, 'pacing')).toHaveText('Relaxed');
});

test('the screen is reachable and usable from the keyboard', async ({ page }) => {
  await page.goto('#/');
  await drawn(page);
  await page.keyboard.press('Control+k');
  await page.getByRole('combobox', { name: 'Command' }).fill('profiles style');
  await expect(page.getByRole('dialog', { name: 'Command palette' }).getByRole('option').first()).toHaveText(/Profiles: the style of your videos/);
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/#\/profiles$/);
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Profiles' })).toHaveAttribute('aria-current', 'page');
  // the list moves with the arrow keys
  await entry(page, 'talking-head').getByRole('button').focus();
  await page.keyboard.press('ArrowDown');
  await expect(entry(page, 'screen-tutorial').getByRole('button')).toBeFocused();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Screen tutorial');
  await page.keyboard.press('ArrowDown');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Podcast');
  await page.keyboard.press('Home');
  await expect(entry(page, 'talking-head').getByRole('button')).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Screen tutorial');  // a copy stops when the selection moves
  // duplicate from the palette, move a slider, wipe the sample, save and cancel
  await page.keyboard.press('Control+k');
  await page.getByRole('combobox', { name: 'Command' }).fill('duplicate profile');
  // offered once the profile just selected has loaded
  await expect(page.getByRole('dialog', { name: 'Command palette' }).getByRole('option').first()).toHaveText(/Duplicate this profile/);
  await page.keyboard.press('Enter');
  await expect(status(page)).toContainText('Not saved yet');
  await slider(page, 'Graphics').focus();
  await page.keyboard.press('ArrowRight');
  await expect(word(page, 'graphics')).toHaveText('All cards');
  await expect(slider(page, 'Graphics')).toHaveAttribute('aria-valuetext', 'All cards');
  await page.getByRole('tab', { name: 'Preview' }).focus();
  await page.keyboard.press('ArrowRight');
  await expect(page.getByRole('tab', { name: 'Questions' })).toBeFocused();
  await expect(page.getByRole('tab', { name: 'Questions' })).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('Control+s');
  await expect(dialog(page)).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog(page)).toBeHidden();
  // the inspector closes and opens with its key
  await page.keyboard.press('Control+Alt+i');
  await expect(style(page)).toBeHidden();
  await page.keyboard.press('Control+Alt+i');
  await expect(style(page)).toBeVisible();
  // every button that names a command has that command
  const named = await page.locator('#app [data-command]:visible').evaluateAll((els) => [...new Set(els.map((e) => e.getAttribute('data-command')!))]);
  expect(named).toEqual(expect.arrayContaining(['profiles.new', 'profiles.save', 'profiles.revert', 'profiles.keys', 'panel.inspector']));
  await page.keyboard.press('Control+k');
  await page.getByRole('combobox', { name: 'Command' }).fill('profile');
  const listed = await page.getByRole('dialog', { name: 'Command palette' }).locator('[data-command]').evaluateAll((els) => els.map((e) => e.getAttribute('data-command')));
  for (const id of ['profiles.new', 'profiles.save', 'profiles.keys']) expect(listed).toContain(id);
});

test('an older Rushes: answers only, no sample, and the keys to write by hand', async ({ page }) => {
  await without(page, 'profile_keys', 'profile_preview');
  await duplicate(page, 'vlog');
  await expect(page.getByRole('tab')).toHaveText(['Questions', 'File']);
  await expect(page.getByTestId('profile-sample')).toHaveCount(0);
  for (const label of ['Pacing', 'Captions', 'Room sound']) await expect(slider(page, label)).toBeEnabled();
  for (const label of ['Camera motion', 'Look', 'Graphics']) await expect(slider(page, label)).toBeDisabled();
  await expect(macro(page, 'camera')).toContainText('takes this from the profile’s file');
  const keys = style(page).getByRole('switch', { name: /^Show keys/ });
  if ((await keys.getAttribute('aria-checked')) !== 'true') await keys.click();
  await expect(style(page).getByRole('group', { name: 'Keys of Camera motion' })).toContainText('moves.style');
  await expect(style(page).getByRole('group', { name: 'Keys of Pacing' }).getByRole('spinbutton')).toHaveCount(0);
  await expect(style(page).getByRole('group', { name: 'Keys of Pacing' })).toContainText('0.75');
  await slider(page, 'Pacing').press('End');
  const sent = page.waitForRequest((r) => r.url().includes('/api/profile/save'));
  await saveAs(page, 'Older serve');
  const body = (await sent).postDataJSON() as Record<string, unknown>;
  expect(Object.keys(body).sort()).toEqual(['answers', 'overwrite']);
  await expect(status(page)).toContainText('Saved as older-serve');
  // a built-in profile has no sample here, and says why
  await entry(page, 'vlog').getByRole('button').click();
  await expect(page.getByRole('heading', { name: 'No sample from here yet' })).toBeVisible();
});

test('a profile without a service of its own says that the choice is for all profiles (#1031)', async ({ page }) => {
  await page.route(/\/api\/ai(\?|$)/, async (route) => {
    const r = await route.fetch();
    const body = await r.json();
    body.data.own = false;
    await route.fulfill({ response: r, json: body });
  });
  await open(page, 'podcast-2cam');
  await expect(style(page).getByText('which is for every profile that does not name its own service')).toBeVisible();
  await expect(style(page).getByText('duplicate this one and save the copy')).toBeVisible();
  await expect(style(page).getByRole('button', { name: 'AI services for this profile' })).toHaveCount(0);
  await style(page).getByRole('button', { name: 'AI services for all profiles' }).click();
  await expect(page).toHaveURL(/#\/settings\/ai$/);
});

test('a profile gets an AI service of its own, saved in it, and gives it back (#1031)', async ({ page }) => {
  const id = 'family-videos';
  await duplicate(page, 'vlog');
  await saveAs(page, 'Family videos');
  await expect(page).toHaveURL(new RegExp(`#/profiles/${id}$`));
  await expect(style(page).getByTestId('profile-ai')).toContainText('Local model server');
  await style(page).getByRole('button', { name: 'AI services for this profile' }).click();
<<<<<<< HEAD
  await expect(page).toHaveURL(/#\/settings\/ai$/);
  await expect(page.locator('#current-title')).toHaveText('In use for Podcast');
  await page.getByRole('link', { name: 'Open the profile' }).click();
  await expect(page).toHaveURL(/#\/profiles\/podcast-2cam$/);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Podcast');
||||||| 2fce74c2f
  await expect(page).toHaveURL(/#\/settings\/ai$/);
  await expect(page.locator('#current-title')).toHaveText('In use for Two-camera podcast');
  await page.getByRole('link', { name: 'Open the profile' }).click();
  await expect(page).toHaveURL(/#\/profiles\/podcast-2cam$/);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Two-camera podcast');
=======
  await expect(page).toHaveURL(new RegExp(`#/profiles/${id}$`));
  await expect(page.getByRole('tab', { name: 'AI' })).toHaveAttribute('aria-selected', 'true');
  const pane = page.locator('#pf-stage');
  await expect(pane.getByText('It follows the choice for all profiles.')).toBeVisible();
  await expect(pane.locator('[data-service="local"] .whose')).toHaveText('This profile only');
  await pane.getByRole('button', { name: 'Use this: No AI' }).click();
  await expect(pane.getByText('Saved in this profile.')).toBeVisible();
  await expect(style(page).getByTestId('profile-ai')).toContainText('No AI · Sends nothing');
  await expect(style(page).getByText('Chosen in this profile.')).toBeVisible();
  // the page for all profiles did not change, and says at its switches whom they are for
  await page.goto('#/settings/ai');
  await expect(page.locator('#current-title')).toHaveText('In use for all profiles');
  await expect(page.locator('[data-service="local"]').getByRole('switch')).toHaveAttribute('aria-checked', 'true');
  for (const service of ['local', 'provider:openai']) await expect(page.locator(`[data-service="${service}"] .whose`)).toHaveText('All profiles');
  await open(page, id);
  await page.getByRole('tab', { name: 'AI' }).click();
  await pane.getByRole('button', { name: 'Follow the settings' }).click();
  await expect(style(page).getByTestId('profile-ai')).toContainText('Local model server');
>>>>>>> origin/feat/ai-per-style
});

test('duplicate starts with typed values from the selected profile', async ({ page }) => {
  const values = {
    'cut.max_pause': 0.41, 'cut.pre_roll': 0.11, 'cut.post_roll': 0.17, 'cut.max_cuts_per_min': 19,
    'captions.position': 0.72, 'captions.style': 'highlight', 'captions.highlight': 'both',
    'sound.ambience': 'none', 'moves.style': 'energetic', 'skin.enabled': false, 'bokeh.enabled': false,
    'render.width': 720, 'render.height': 1280, 'ingest.audio_track': 0,
  };
  await page.route('**/api/profiles/gameplay/explain', (route) => route.fulfill({ json: {
    ok: true, data: Object.entries(values).map(([key, value]) => ({ key, value, from: 'base' })),
  } }));
  const draft = page.waitForRequest((r) => r.url().includes('/api/profile/draft'));
  await duplicate(page, 'gameplay');
  await expect(word(page, 'pacing')).toHaveText('Custom');
  await expect(word(page, 'sound')).toHaveText('Off');
  await expect(word(page, 'camera')).toHaveText('Lively');
  await expect(word(page, 'captions')).toHaveText('Highlighted');
  expect((await draft).postDataJSON()).toMatchObject({
    answers: { base_profile: 'gameplay', ambience: false, audio_track: 0, render_width: 720, render_height: 1280 },
    set: { 'cut.max_pause': 0.41, 'captions.position': 0.72, 'skin.enabled': false },
  });
});

test('on a phone the profile sits under the picker, at the full width', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('#/profiles/vlog');
  const at = await page.getByRole('heading', { name: 'Vlog', exact: true }).boundingBox();
  const picker = page.getByRole('combobox', { name: 'Profile', exact: true });
  await expect(picker).toBeVisible();
  const above = await picker.boundingBox();
  expect(at!.y).toBeGreaterThanOrEqual(above!.y + above!.height);
  expect(at!.x + at!.width).toBeLessThanOrEqual(390);
  expect(at!.width).toBeGreaterThan(20);
});

test('what a profile asks is seen and changed where the profile is edited', async ({ page }) => {
  await page.route('**/api/contract', async (route) => {
    const doc = await (await route.fetch()).json();
    doc.data.serve.capabilities.style = true;
    await route.fulfill({ json: doc });
  });
  const answer = (data: unknown) => ({ json: { rushes_json: 1, command: 'profile', ok: true, warnings: [], error: null, data } });
  let settled = [{ what: 'sound', about: 'Sound', values: { 'sound.music': 'none' } }];
  let level = '';
  const sent: unknown[] = [];
  await page.route('**/api/profiles/asks-me/explain', (r) => r.fulfill(answer([{ key: 'review.level', value: level, from: 'defaults' }, { key: 'sound.music', value: 'none', from: 'defaults' }])));
  await page.route('**/api/profiles/asks-me/history', (r) => r.fulfill(answer({ profile: 'vlog', versions: [] })));
  await page.route('**/api/profiles/asks-me/learn', (r) => {
    if (r.request().method() === 'POST') { sent.push(r.request().postDataJSON()); settled = []; }
    return r.fulfill(answer({ rows: [], blocked_by_lock: [], rejected: [], takes: [], settled }));
  });
  await page.route('**/api/profiles/asks-me/notes', (r) => {
    const body = r.request().postDataJSON();
    sent.push(body);
    level = body.rows[0].value;
    return r.fulfill(answer({ phrases: [], rows: [], unmapped: [], unchanged: [], conflicts: [], blocked_by_lock: [], warnings: [], saved: { 'review.level': level } }));
  });
  await duplicate(page, 'vlog');
  await saveAs(page, 'asks-me');
  await page.getByRole('tab', { name: 'Style' }).click();
  const box = page.getByRole('region', { name: 'What it asks you' });
  await expect(box).toContainText('Your answers, not asked any more');
  const cdp = await page.context().newCDPSession(page);
  for (const [width, height] of [[1440, 900], [1024, 768], [390, 844]]) {
    await cdp.send('Emulation.setTouchEmulationEnabled', { enabled: width === 390 });
    await page.setViewportSize({ width, height });
    await box.scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect(await faint(box)).toEqual([]);
    if (width === 390) for (const el of [box.getByRole('button'), box.getByRole('combobox')]) expect((await el.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/profile-${width}.png` });
  }
  await cdp.send('Emulation.setTouchEmulationEnabled', { enabled: false });
  await page.setViewportSize({ width: 1600, height: 900 });
  await box.getByLabel('How much it asks at first').selectOption('Hands-on');
  await expect(page.getByText('Videos of this profile start hands-on. What you choose in a project wins.')).toBeVisible();
  await box.getByRole('button', { name: 'Ask me again: Sound' }).click();
  await expect(page.getByText('Sound: you are asked again.')).toBeVisible();
  await expect(box).not.toContainText('Your answers');
  await expect(box.getByLabel('How much it asks at first')).toHaveValue('hands-on');
  expect(sent).toEqual([{ write: true, rows: [{ key: 'review.level', value: 'hands-on', phrase: 'chosen in the studio' }] }, { ask_again: ['sound'] }]);
});

test('a saved level shows no error on any tab, and the profile is still changed and saved after it', async ({ page }) => {
  await page.route('**/api/contract', async (route) => {
    const doc = await (await route.fetch()).json();
    doc.data.serve.capabilities.style = true;
    await route.fulfill({ json: doc });
  });
  const answer = (data: unknown) => ({ json: { rushes_json: 1, command: 'profile', ok: true, warnings: [], error: null, data } });
  let level = '';
  await page.route('**/api/profiles/keeps-level/explain', (r) => r.fulfill(answer([{ key: 'review.level', value: level, from: 'defaults' }])));
  await page.route('**/api/profiles/keeps-level/history', (r) => r.fulfill(answer({ profile: 'keeps-level', versions: [] })));
  await page.route('**/api/profiles/keeps-level/learn', (r) => r.fulfill(answer({ rows: [], blocked_by_lock: [], rejected: [], takes: [], settled: [] })));
  await page.route('**/api/profiles/keeps-level/notes', (r) => {
    level = r.request().postDataJSON().rows[0].value;
    return r.fulfill(answer({ phrases: [], rows: [], unmapped: [], unchanged: [], conflicts: [], blocked_by_lock: [], warnings: [], saved: { 'review.level': level } }));
  });
  await duplicate(page, 'vlog');
  await saveAs(page, 'keeps-level');
  await page.getByRole('tab', { name: 'Style' }).click();
  // the server's own check of the same choices, which the bar at the bottom reports
  const checked = page.waitForResponse((r) => r.url().includes('/api/profile/draft') && r.request().postDataJSON().set?.['review.level'] === 'hands-on');
  await page.getByLabel('How much it asks at first').selectOption('Hands-on');
  expect((await (await checked).json()).data?.errors).toEqual([]);
  for (const name of ['Style', 'Preview', 'Questions', 'File']) {
    await page.getByRole('tab', { name, exact: true }).click();
    await expect(status(page)).toContainText('Saved');
    await expect(status(page).locator('.bad')).toHaveCount(0);
  }
  await expect(page.getByTestId('profile-file')).toContainText('[review]\nlevel = "hands-on"');
  if (process.env.SHOTS) for (const [width, height] of [[3840, 2160], [390, 844]]) {
    await page.setViewportSize({ width, height });
    await page.getByRole('tab', { name: 'Style' }).click();
    await page.getByLabel('How much it asks at first').scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${process.env.SHOTS}/level-${width}.png` });
  }
  await page.setViewportSize({ width: 1600, height: 900 });

  await slider(page, 'Camera motion').focus();
  await page.keyboard.press('Home');
  await expect(status(page)).toContainText('Changed, not saved');
  await expect(status(page).locator('.bad')).toHaveCount(0);
  const saved = page.waitForRequest((r) => r.url().includes('/api/profile/save'));
  await saveAs(page, 'keeps-level', 'Replace');
  expect((await saved).postDataJSON().set).toMatchObject({ 'review.level': 'hands-on', 'moves.style': 'off' });
  await expect(status(page)).toContainText('Saved');
});
