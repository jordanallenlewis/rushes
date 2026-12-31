import { expect, test, type Page } from '@playwright/test';
import { drawn } from './util';

// The Hardware screen and the settings, against a mock of their own: these tests turn devices off, make the worker
// stop answering (POST /mock/hardware, the mock's own switch) and turn AI off. Each puts back what it changed.

const KEEP = 'Keep the GPU reserved while the studio is open';
const devices = (page: Page) => page.getByRole('list', { name: 'Devices' });
const device = (page: Page, id: string) => page.locator(`[data-device="${id}"]`);
const state = (page: Page, id: string) => device(page, id).getByTestId('device-state');
const details = (page: Page) => page.getByRole('complementary', { name: 'Device' });
const palette = (page: Page) => page.getByRole('dialog', { name: 'Command palette' });
const field = (page: Page) => page.getByRole('combobox', { name: 'Command' });
const worker = (page: Page, to: 'offline' | 'ok') =>
  page.evaluate((w) => fetch('mock/hardware', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ worker: w }) }).then((r) => r.ok), to);
/** An older serve: the same contract without some capabilities. */
const without = (page: Page, ...caps: string[]) =>
  page.route('**/api/contract', async (route) => {
    const r = await route.fetch();
    const body = await r.json();
    for (const c of caps) body.data.serve.capabilities[c] = false;
    await route.fulfill({ json: body });
  });
const expand = async (page: Page) => {
  await page.locator('[data-computer="local"] .disclosure').click();
  await page.locator('[data-computer="env"] .disclosure').click();
};
const hardware = async (page: Page) => {
  await page.goto('#/hardware');
  await expand(page);
  await expect(device(page, 'nvidia-0').getByRole('meter').first()).toBeVisible();
};
const run = async (page: Page, words: string, title: string | RegExp) => {
  await drawn(page);
  await page.keyboard.press('Control+k');
  await field(page).fill(words);
  await expect(palette(page).getByRole('option').first()).toHaveText(title);
  await page.keyboard.press('Enter');
  await expect(palette(page)).toBeHidden();
};

test.describe('hardware', () => {
  test('three computers fit with live load, including an idle paired CPU, and keyboard details', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.route('**/api/workers', async route => {
      const json = await (await route.fetch()).json();
      json.data.workers.push({ id: 'studio', name: 'Studio', source: 'paired', state: 'ok',
        devices: [{ name: 'Studio processor', kind: 'CPU', backend: 'cpu', on: true }] });
      await route.fulfill({ json });
    });
    await page.route('**/api/hardware/live', async route => {
      const json = await (await route.fetch()).json();
      json.data.devices.push({ id: 'paired-studio-cpu', state: 'ready', util: 0, temp_c: null, total_mib: null, used_mib: null });
      await route.fulfill({ json });
    });
    await page.goto('#/hardware');
    const rows = devices(page).locator('[data-computer]');
    await expect(rows).toHaveCount(3);
    await expect(rows.last().getByRole('meter')).toHaveAttribute('aria-valuenow', '0');
    await expect(rows.last().getByRole('status')).toHaveText('Can smooth skin and export video.');
    await expect(rows.first().getByRole('button', { name: /Install/ })).toHaveCount(0);
    await expect(rows.last()).toBeInViewport({ ratio: 1 });
    await expect(rows.getByRole('checkbox')).toHaveCount(0);
    const button = rows.last().getByRole('button', { name: 'Details for Studio' });
    await button.press('Enter');
    await expect(rows.last().getByRole('switch')).toBeVisible();
    await button.press('Space');
    await expect(rows.last().getByRole('switch')).toBeHidden();
    await rows.last().getByRole('button', { name: 'Install to separate a person…' }).press('Enter');
    await expect(rows.last().getByRole('checkbox')).toBeFocused();
    await expect(rows.last().getByRole('button', { name: /Download what's missing/ })).toBeVisible();
    await expect(rows.last()).not.toContainText('Parts are missing');
  });

  test('the graphics filters are added, stopped and removed in Hardware', async ({ page }) => {
    const set = (body: object) => page.evaluate((b) => fetch('mock/readiness', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(b) }).then((r) => r.ok), body);
    const part = { id: 'pytorch', name: 'Graphics filters', size: 2.1e9, licence: 'BSD-3-Clause', download: true, finish: true, fix: '' };
    await hardware(page);
    try {
      await set({ missing: [{ task: 'Smooth skin', parts: [part] }, { task: 'Blur the background', parts: [part] }] });
      await page.reload();
      await expand(page);
      await page.getByRole('button', { name: 'Add graphics filters (2.1 GB)' }).click();
      await expect(page.getByRole('progressbar', { name: 'Download progress' })).toBeVisible();
      await page.getByRole('button', { name: 'Pause', exact: true }).click();
      await expect(page.getByText(/Download paused/)).toBeVisible();
      await page.getByRole('button', { name: 'Resume', exact: true }).click();
      await page.getByRole('button', { name: 'Cancel', exact: true }).click();
      await expect(page.getByRole('button', { name: 'Add graphics filters (2.1 GB)' })).toBeVisible();
      await set({ missing: [], added: [{ id: 'pytorch', name: 'Graphics filters', size: 2.1e9 }] });
      await page.reload();
      await expand(page);
      await page.getByTestId('added-pytorch').getByRole('button', { name: 'Remove' }).click();
      await page.getByRole('button', { name: 'Remove them' }).click();
      await expect(page.getByTestId('added-pytorch')).toHaveCount(0);
    } finally {
      await set({});
    }
  });

  // The switch is a 28 x 16 pill (inside a 44 px target on touch); in a narrow row it must not stretch.
  for (const hasTouch of [false, true]) test(`the sharing switch keeps its shape at every width${hasTouch ? ', on touch' : ''}`, async ({ browser }, info) => {
    const context = await browser.newContext({ baseURL: info.project.use.baseURL, hasTouch, isMobile: hasTouch });
    const page = await context.newPage();
    for (const width of [390, 700, 1024, 1440]) {
      await page.setViewportSize({ width, height: 844 });
      await page.goto('#/hardware');
      const share = page.locator('[data-command="hardware.share"]');
      await expect(share).toBeVisible();
      const size = await share.evaluate((el) => {
        const r = el.getBoundingClientRect();
        const pill = getComputedStyle(el, '::before');
        return { target: [r.width, r.height], pill: [pill.width, pill.height] };
      });
      expect(size.target, `at ${width}`).toEqual(hasTouch ? [44, 44] : [28, 16]);
      if (hasTouch) expect(size.pill, `at ${width}`).toEqual(['28px', '16px']);
    }
    await context.close();
  });

  test('one 56 px row per device: its kind, 2 px meters with mono numbers, its state and a switch', async ({ page }) => {
    await hardware(page);
    await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Hardware' })).toHaveAttribute('aria-current', 'page');
    const rows = devices(page).locator('[data-device]');
    await expect(rows).toHaveCount(4);
    expect(await rows.evaluateAll((els) => els.map((e) => e.getBoundingClientRect().height))).toEqual([56, 56, 56, 56]);
    await expect(device(page, 'nvidia-0')).toContainText('Local GPU');
    await expect(device(page, 'worker')).toContainText('Remote GPU');
    await expect(device(page, 'cpu')).toContainText('CPU');
    await expect(state(page, 'intel-0')).toHaveText('Not used');
    await expect(device(page, 'intel-0')).toContainText('Built-in graphics');
    await expect(device(page, 'cpu')).toContainText('Example CPU 16');

    const memory = device(page, 'nvidia-0').getByRole('meter', { name: 'Memory of Example GPU 16' });
    expect((await memory.boundingBox())!.height).toBe(2);
    await expect(memory).toHaveAttribute('aria-valuetext', /^\d+\.\d \/ 16 GB$/);
    const numbers = device(page, 'nvidia-0').locator('.meter .num');
    await expect(numbers.first()).toHaveText(/^\d+\.\d \/ 16 GB$/);
    await expect(numbers.nth(1)).toHaveText(/^\d+ %$/);
    await expect(device(page, 'nvidia-0').locator('.temp')).toHaveText(/^\d+ °C$/);
    expect(await numbers.first().evaluate((e) => getComputedStyle(e).fontFamily)).toContain('JetBrains Mono');

    // another program on the GPU is one warning line on the row, not a paragraph
    await expect(state(page, 'nvidia-0')).toHaveText('Ready');
    const warning = device(page, 'nvidia-0').getByTestId('device-warning');
    await expect(warning).toHaveText('example-game uses 4.2 GB');
    const colours = await warning.evaluate((e) => {
      const probe = document.createElement('i');
      probe.style.color = 'var(--c-warning)';
      document.body.append(probe);
      const want = getComputedStyle(probe).color;
      probe.remove();
      return [getComputedStyle(e).color, want];
    });
    expect(colours[0]).toBe(colours[1]);

    await expect(page.getByRole('switch', { name: 'Use Example GPU 16 for Rushes' })).toHaveAttribute('aria-checked', 'true');
    await expect(page.getByRole('switch', { name: 'Use Example GPU 24 for Rushes' })).toHaveAttribute('aria-checked', 'true');
    await expect(device(page, 'cpu').getByRole('switch')).toHaveCount(0);
    // adding a worker is a secondary action: this screen has no primary button
    await expect(page.getByRole('button', { name: 'Add device' })).toBeVisible();
    await expect(page.locator('#app .btn.primary:visible')).toHaveCount(0);
  });

  test('rename on a phone, cancel and restore the default', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await page.goto('#/hardware');
    const local = page.locator('[data-computer=local]');
    const rename = local.getByRole('button', { name: /Rename/ });
    const field = local.getByRole('textbox');
    await rename.click();
    await field.fill('Cancel me');
    await field.press('Escape');
    await expect(rename).toBeFocused();
    await rename.click();
    await field.fill('A'.repeat(60));
    await field.press('Enter');
    await expect(local.getByRole('heading')).toHaveText('A'.repeat(60));
    expect(await page.locator('.hardware').evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    await rename.click();
    await field.fill('');
    await field.press('Enter');
    await expect(local.getByRole('heading')).toHaveText('Editing desk');
  });

  test('the meters update once a second and nothing moves', async ({ page }) => {
    let samples = 0;
    page.on('response', (r) => { if (r.url().includes('/api/hardware/live')) samples++; });
    await hardware(page);
    const boxes = () => devices(page).locator('li, li > *').evaluateAll((els) => els.map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round).join(' '); }));
    const before = await boxes();
    const text = await devices(page).innerText();
    const from = samples;
    await page.waitForTimeout(3300);
    expect(samples - from).toBeGreaterThanOrEqual(3);
    expect(samples - from).toBeLessThanOrEqual(4);
    expect(await devices(page).innerText()).not.toBe(text);
    expect(await boxes()).toEqual(before);
  });

  test('a worker that stops answering is offline on its row within five seconds', async ({ page }) => {
    await hardware(page);
    await expect(state(page, 'worker')).toHaveText('Ready');
    try {
      expect(await worker(page, 'offline')).toBe(true);
      await expect(state(page, 'worker')).toHaveText(/^Offline since \d\d:\d\d$/, { timeout: 5000 });
      await expect(state(page, 'worker')).toHaveClass(/danger/);
      await expect(device(page, 'worker').getByRole('meter')).toHaveCount(0);
      await device(page, 'worker').getByRole('button', { name: /^Example GPU 24/ }).click();
      await expect(details(page)).toContainText('It did not answer: no answer in 2 s');
    } finally {
      await worker(page, 'ok');
    }
    await expect(state(page, 'worker')).toHaveText('Ready');
  });

  test('a serve without live numbers still shows the states, and an offline worker within five seconds', async ({ page }) => {
    await without(page, 'hardware_live');
    await page.goto('#/hardware');
    await expand(page);
    await expect(state(page, 'worker')).toHaveText('Ready');
    await expect(devices(page).getByRole('meter')).toHaveCount(0);
    await expect(device(page, 'nvidia-0')).toContainText('Local GPU · 16 GB');
    await expect(page.getByText('does not report live memory and load')).toBeVisible();
    await expect(details(page).getByRole('heading', { name: 'Last jobs' })).toHaveCount(0);
    try {
      await worker(page, 'offline');
      await expect(state(page, 'worker')).toHaveText(/^Offline since \d\d:\d\d$/, { timeout: 5000 });
    } finally {
      await worker(page, 'ok');
    }
  });

  test('selecting a row opens the inspector: the reservation, the last jobs, a worker\'s address and its test', async ({ page }) => {
    await hardware(page);
    await expect(details(page)).toBeVisible(); // a wide window starts with it open
    await page.getByRole('button', { name: 'Hide the inspector' }).click();
    await expect(details(page)).toBeHidden();
    await device(page, 'worker').getByRole('button', { name: /^Example GPU 24/ }).click();
    await expect(details(page).getByRole('heading', { name: 'Example GPU 24' })).toBeVisible();
    await expect(details(page).getByTestId('worker-url')).toHaveText('http://gpu-box.example:8477');
    await details(page).getByRole('button', { name: 'Test connection' }).click();
    await expect(details(page).getByRole('status')).toHaveText('Answered in 12 ms. No footage was sent.');
    await expect(details(page).locator('.jobs li')).toHaveCount(4);

    // the arrow keys move along the rows, and the inspector follows
    await device(page, 'worker').locator('.pick').focus();
    await page.keyboard.press('ArrowUp');
    await expect(device(page, 'intel-0').locator('.pick')).toBeFocused();
    await page.keyboard.press('Home');
    await expect(device(page, 'nvidia-0').locator('.pick')).toBeFocused();
    await expect(details(page).getByRole('heading', { name: 'Editing desk · Example GPU 16' })).toBeVisible();
    const jobs = details(page).locator('.jobs li');
    await expect(jobs).toHaveCount(10);
    for (const t of await jobs.locator('.num').allInnerTexts()) expect(t).toMatch(/^(\d+ s|\d+ min \d\d s)$/);
    await expect(details(page)).toContainText('Reserved for Rushes while a run is active');

    // the reservation: the switch of the first run is under "More options", and it is saved at once
    await details(page).getByText('More options').click();
    const keep = details(page).getByRole('switch', { name: KEEP });
    await expect(keep).toHaveAttribute('aria-checked', 'false');
    await keep.click();
    await expect(details(page).getByText('The GPU is reserved now for the open studio.')).toBeVisible();
    await expect(keep).toBeFocused();
    await expect(page.getByText('Saved. It applies to the next run.')).toBeVisible();
    await details(page).getByRole('button', { name: 'Release the GPU' }).click();
    await expect(page.getByText('Released. Nothing was stopped.')).toBeVisible();
    await keep.click();
    await expect(keep).toHaveAttribute('aria-checked', 'false');
    await expect(keep).toBeVisible(); // "More options" stays open
  });

  test('every control is in the palette: "Use GPU…" from another screen, the switches, "Add device"', async ({ page }) => {
    await page.goto('');
    await expect(page.locator('article[data-take]').first()).toBeVisible();
    await run(page, 'use gpu', 'Use GPU…');
    await expect(page).toHaveURL(/#\/hardware$/);
    const gpu = page.getByRole('switch', { name: 'Use Example GPU 16 for Rushes' });
    await expect(gpu).toBeFocused();
    await page.keyboard.press('Space');
    await expect(gpu).toHaveAttribute('aria-checked', 'false');
    await expect(state(page, 'nvidia-0')).toHaveText('Off');
    await run(page, 'use the gpu', 'Use the GPU for Rushes: turn on');
    await expect(gpu).toHaveAttribute('aria-checked', 'true');
    await run(page, 'use the remote device', 'Use the remote device for Rushes: turn off');
    await expect(page.getByRole('switch', { name: 'Use Example GPU 24 for Rushes' })).toHaveAttribute('aria-checked', 'false');
    await run(page, 'use the remote device', 'Use the remote device for Rushes: turn on');
    await run(page, 'test the connection', 'Test the connection to the device');
    await expect(details(page).getByRole('status')).toHaveText('Answered in 12 ms. No footage was sent.');
    await run(page, 'keep the gpu reserved', `${KEEP}: turn on`);
    await expect(details(page).getByRole('heading', { name: 'Example GPU 24' })).toBeVisible();
    await run(page, 'keep the gpu reserved', `${KEEP}: turn off`);

    await page.goto('#/settings');
    await run(page, 'add device', 'Add device…');
    await expect(page).toHaveURL(/#\/hardware$/);
    await expect(page.getByRole('dialog', { name: 'Add device' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: 'Add device' })).toBeHidden();
  });

  test('Add device is a 480 px dialog: the address, the code read from that screen, Pair; then test, switch and remove it', async ({ page }) => {
    await hardware(page);
    const open = page.getByRole('button', { name: 'Add device' });
    await open.click();
    const dialog = page.getByRole('dialog', { name: 'Add device' });
    expect(await dialog.evaluate((e) => (e as HTMLElement).offsetWidth)).toBe(480);
    const address = dialog.getByLabel('Address');
    await expect(address).toBeFocused();
    await expect(page.locator('.btn.primary:visible')).toHaveCount(1);
    const code = dialog.getByLabel('Code shown on that device');
    const pair = dialog.getByRole('button', { name: 'Pair', exact: true });
    await expect(pair).toBeDisabled();
    await expect(dialog.getByRole('button', { name: 'Show a code there' })).toHaveCount(0); // a code opens over there only
    await expect(dialog.locator('#aw-result')).toContainText('Show a code');
    // a letter typed here is the address, not a shortcut of the screen under the dialog
    await address.pressSequentially('gn');
    await expect(page).toHaveURL(/#\/hardware$/);
    await address.fill('down.example');
    await code.fill('246 810');
    await pair.click();
    await expect(dialog.locator('#aw-result')).toContainText('does not answer at https://down.example:8792');

    await address.fill('second-box.example');
    await code.fill('111 111');
    await pair.click();
    await expect(dialog.locator('#aw-result')).toContainText('wrong code (2 tries left)');
    await code.fill('246 810');
    await code.press('Enter');
    await dialog.getByRole('button', { name: /Download what's missing/ }).click();
    await expect(dialog).toContainText('Downloading');
    await expect(dialog).toContainText('Ready to help');
    await dialog.getByRole('button', { name: 'Done' }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText('Example GPU 12 was paired. It applies to the next run.')).toBeVisible();
    // the worker of the fixture stays: several workers at once, each device with its own switch
    await expect(device(page, 'worker')).toContainText('Example GPU 24');
    const row = devices(page).locator('[data-device]', { hasText: 'Example GPU 12' });
    await expect(row).toContainText('GPU · CUDA');
    await expect(row.getByTestId('device-state')).toHaveText('Ready');
    await expect(details(page).getByTestId('worker-url')).toHaveText('https://second-box.example:8792');
    await details(page).getByRole('button', { name: 'Test connection' }).click();
    await expect(details(page).getByRole('status')).toHaveText('Answered in 12 ms. No footage was sent.');
    const sw = page.getByRole('switch', { name: 'Use Example GPU 12 for Rushes' });
    await sw.click();
    await expect(sw).toHaveAttribute('aria-checked', 'false');
    await expect(row.getByTestId('device-state')).toHaveText('Off');
    await details(page).getByTestId('worker-remove').click();
    await expect(page.getByText('was removed. Neither device can use the other now.')).toBeVisible();
    await expect(devices(page).locator('[data-device]', { hasText: 'Example GPU 12' })).toHaveCount(0);

    // Escape closes the dialog and the focus goes back to its button
    await open.click();
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(open).toBeFocused();
  });

  test('Add device says before Pair that both may use each other, and holds this device’s own switch', async ({ page }) => {
    await hardware(page);
    const dialog = page.getByRole('dialog', { name: 'Add device' });
    const add = async (host: string, share?: boolean) => {
      await page.getByRole('button', { name: 'Add device' }).click();
      await expect(dialog).toContainText('Both devices may then use each other');
      const sw = dialog.getByRole('switch', { name: 'Others may use this device' });
      if (share !== undefined && (await sw.getAttribute('aria-checked')) !== String(share)) await sw.click();
      await dialog.getByLabel('Address').fill(host);
      await dialog.getByLabel('Code shown on that device').fill('246 810');
      await dialog.getByRole('button', { name: 'Pair', exact: true }).click();
      const said = await dialog.getByTestId('pair-made').innerText();
      await dialog.getByRole('button', { name: 'Done' }).click();
      return said;
    };
    const share = page.getByTestId('sharing').getByRole('switch', { name: 'Others may use this device' });
    if ((await share.getAttribute('aria-checked')) === 'true') await share.click();
    await expect(share).toHaveAttribute('aria-checked', 'false');
    expect(await add('second-box.example', false)).toContain('not the other way round until Others may use this device is on');
    await expect(share).toHaveAttribute('aria-checked', 'false'); // the owner said no: pairing did not do it
    expect(await add('third-box.example', true)).toBe('You may use each other.');
    await expect(share).toHaveAttribute('aria-checked', 'true');
    expect(await add('blocked-box.example')).toContain('gets no answer from this one');
    await expect(details(page).getByTestId('worker-both')).toContainText('That one gets no answer from this device yet');

    // an older device pairs in one direction, and the other one is a click here and one there
    expect(await add('old-box.example')).toContain('older Rushes');
    await expect(details(page).getByTestId('worker-oneway')).toContainText('One way');
    await details(page).getByTestId('worker-use-both').click();
    await expect(details(page).getByTestId('worker-offer')).toContainText('482 913');
    for (let left = 4; left > 0; left--) { // the other tests of this file read the list
      await devices(page).locator('[data-device^="paired-"] .pick').first().click();
      await details(page).getByTestId('worker-remove').click();
      await expect(devices(page).locator('[data-device^="paired-"]')).toHaveCount(left - 1);
    }
    await share.click();
  });

  test('a device paired in one direction asks for the other: its number, Agree or Not now', async ({ page }) => {
    await hardware(page);
    await page.request.post(new URL('/mock/ask', page.url()).href, { data: {} });
    await page.reload();
    const ask = page.getByTestId('sharing-ask');
    await expect(ask).toContainText('Example laptop asks that you may use each other');
    await expect(ask).toContainText('482 913');
    const pairs = page.getByTestId('sharing-pairs');
    await expect(pairs).toContainText('one way');
    await ask.getByRole('button', { name: 'Agree' }).click();
    await expect(ask).toHaveCount(0);
    await expect(pairs).not.toContainText('one way');
    await pairs.getByRole('button', { name: 'Remove' }).click();
    await expect(pairs).toHaveCount(0);
    await page.getByTestId('sharing').getByRole('switch', { name: 'Others may use this device' }).click();
  });

  test('Others may use this device: off by default, says what others may do, shows the address, a code on request and the pairs', async ({ page }) => {
    await hardware(page);
    const share = page.getByTestId('sharing');
    const sw = share.getByRole('switch', { name: 'Others may use this device' });
    await expect(sw).toHaveAttribute('aria-checked', 'false');
    await expect(share).toContainText('Devices you pair with can send footage here');
    await sw.click();
    await expect(sw).toHaveAttribute('aria-checked', 'true');
    await expect(share.getByTestId('sharing-address')).toHaveText('https://studio-pc.local:8792');
    await expect(share.getByTestId('sharing-code')).toHaveCount(0); // no code until the person here asks for one
    await share.getByRole('button', { name: 'Show a code' }).click();
    await expect(share.getByTestId('sharing-code')).toContainText('135 790');
    const permission = share.getByRole('switch', { name: 'Paired devices may add missing Rushes parts' });
    await expect(permission).toHaveAttribute('aria-checked', 'false');
    await expect(share.getByRole('button', { name: 'Allow', exact: true })).toBeVisible();
    await share.getByRole('button', { name: 'Not now' }).click();
    await expect(share.getByRole('button', { name: 'Not now' })).toBeHidden();
    await permission.click();
    await expect(permission).toHaveAttribute('aria-checked', 'true');
    await expect(share.getByRole('button', { name: 'New code' })).toBeVisible();
    // the mock's other computer pairs at once: announced, then listed with when it was added and last used
    await expect(share.getByTestId('sharing-paired')).toHaveText('Example laptop paired with this device. You may use each other.');
    const pairs = share.getByTestId('sharing-pairs');
    await expect(pairs.locator('li')).toHaveCount(1);
    await expect(pairs).toContainText('last used never');
    await pairs.getByRole('button', { name: 'Remove' }).click();
    await expect(pairs).toHaveCount(0);
    await expect(page.getByText('Example laptop was removed. Neither device can use the other now.')).toBeVisible();
    await sw.click();
    await expect(sw).toHaveAttribute('aria-checked', 'false');
    await expect(share.getByTestId('sharing-address')).toHaveCount(0);
  });

  test('Clear copies: the size with sharing off, cleared with the keyboard, and what was kept', async ({ page }) => {
    await hardware(page);
    const row = page.getByTestId('sharing-copies');
    await expect(row).toContainText('18.2 GB of at most 20.0 GB');
    await expect(row).toContainText('never touches an original');
    const clear = row.getByRole('button', { name: 'Clear copies' });
    await clear.focus();
    await page.keyboard.press('Enter');
    await expect(row.getByRole('status')).toHaveText('Freed 17.0 GB. Kept 1.2 GB in use: a device works with it now or did in the last 30 minutes.');
    await expect(row).toContainText('1.2 GB of at most 20.0 GB');
    await expect(clear).toBeFocused();
  });

  const wall = (page: Page, to: string | null) => page.request.post(new URL('/mock/firewall', page.url()).href, { data: { wall: to } });

  test('a device that is kept out is said here with the steps, and a port opened in a terminal can be closed again', async ({ page }) => {
    await hardware(page);
    const share = page.getByTestId('sharing');
    const sw = share.getByRole('switch', { name: 'Others may use this device' });
    const now = (data: object) => page.request.post(new URL('/mock/firewall', page.url()).href, { data });
    await sw.click();
    await expect(sw).toHaveAttribute('aria-checked', 'true');
    await now({ out: ['Example laptop'], wall: 'public' });
    const box = share.getByTestId('sharing-firewall');
    await expect(box).toContainText('Example laptop gets no answer from this device');
    await expect(box).toContainText('choose Private network');
    await now({ out: ['Example laptop'] });
    await expect(share.getByTestId('sharing-kept-out')).toContainText('although its firewall lets others in');
    await expect(share).not.toContainText('No other device has connected yet');
    await now({ wall: null });
    await expect(share.getByTestId('sharing-kept-out')).toHaveCount(0);
    await sw.click();
    await expect(sw).toHaveAttribute('aria-checked', 'false');
    await now({ undo: 'sudo ufw delete allow proto tcp from 10.0.0.0/8 to any port 8792' });
    await page.reload();
    await expect(share.getByTestId('sharing-undo')).toContainText('closes it again');
    await now({ wall: null });
  });

  test('a full disk pauses the download here, which can be stopped', async ({ page }) => {
    await hardware(page);
    const mock = (data: object) => page.request.post(new URL('/mock/readiness', page.url()).href, { data });
    const part = { id: 'wav2vec2-base-960h-onnx', name: 'Word timing', does: 'Finds where every word starts and ends, for cleaner cuts', size: 378e6, licence: 'Apache-2.0', download: true, finish: true };
    await mock({ missing: [{ task: 'Find every word', parts: [part] }], full: true });
    await page.reload();
    await expand(page);
    const here = page.locator('[data-computer="local"] .readiness');
    await expect(here.getByLabel(/Finds where every word starts and ends/)).toBeChecked();
    await here.getByRole('button', { name: /Download what's missing \(378.0 MB\)/ }).click();
    await expect(here).toContainText('Free 160 MB more on this computer');
    await expect(here).toContainText('What has arrived is kept');
    await here.getByRole('button', { name: 'Cancel' }).click();
    await expect(here.getByRole('button', { name: /Download what's missing/ })).toBeVisible();
    await mock({});
  });

  test('Others may use this device on a new Windows computer: explained, then No, then Yes', async ({ page }) => {
    await hardware(page);
    await wall(page, 'no');
    const share = page.getByTestId('sharing');
    const sw = share.getByRole('switch', { name: 'Others may use this device' });
    const box = share.getByTestId('sharing-firewall');
    await sw.click();
    await expect(box).toContainText('Not shared yet');
    await expect(box).toContainText('Windows PowerShell');
    await expect(sw).toHaveAttribute('aria-checked', 'false');
    await expect(share.locator('.btn.primary')).toHaveCount(1);
    await box.getByRole('button', { name: 'Continue' }).click();
    await expect(box).toContainText('Windows did not get your permission');
    await expect(sw).toHaveAttribute('aria-checked', 'false');
    await wall(page, 'ask');
    await box.getByRole('button', { name: 'Continue' }).click();
    await expect(sw).toHaveAttribute('aria-checked', 'true');
    await expect(box).toContainText('No other device has connected yet');
    await sw.click();
    await expect(sw).toHaveAttribute('aria-checked', 'false');
    await share.getByRole('button', { name: 'Remove the permission' }).click();
    await expect(share.getByRole('button', { name: 'Remove the permission' })).toHaveCount(0);

    await wall(page, 'public');
    await sw.click();
    await expect(box).toContainText('treats this network as public');
    await expect(box.getByRole('button', { name: 'Continue' })).toHaveCount(0); // no question helps there
    await wall(page, null);
    await box.getByRole('button', { name: 'Try again' }).click();
    await expect(sw).toHaveAttribute('aria-checked', 'true');
    await sw.click();
  });

  test('Add device asks about the firewall before it pairs: No pairs nothing, one way is said to be one way, Yes pairs both', async ({ page }) => {
    await hardware(page);
    await wall(page, 'no');
    const dialog = page.getByRole('dialog', { name: 'Add device' });
    const share = page.getByTestId('sharing').getByRole('switch', { name: 'Others may use this device' });
    const paired = devices(page).locator('[data-device^="paired-"]');
    const ask = async (host: string) => {
      await page.getByRole('button', { name: 'Add device' }).click();
      const sw = dialog.getByRole('switch', { name: 'Others may use this device' });
      if ((await sw.getAttribute('aria-checked')) !== 'true') await sw.click();
      await dialog.getByLabel('Address').fill(host);
      await dialog.getByLabel('Code shown on that device').fill('246 810');
      await dialog.getByRole('button', { name: 'Pair', exact: true }).click();
      await expect(dialog.getByTestId('pair-firewall')).toContainText('Not paired yet');
    };
    const step = dialog.getByTestId('pair-firewall');
    await ask('second-box.example');
    await expect(step).toContainText('Windows PowerShell');
    await expect(step).toContainText('this device can use the other one, but not the other way round until it is allowed');
    await dialog.getByRole('button', { name: 'Continue' }).click();
    await expect(step).toContainText('Windows did not get your permission');
    await dialog.getByRole('button', { name: 'Cancel' }).click(); // stop: nothing was paired, and the page asks nothing
    await expect(dialog).toBeHidden();
    await expect(paired).toHaveCount(0);
    await expect(page.getByTestId('sharing-firewall')).toHaveCount(0);

    await ask('second-box.example');
    await dialog.getByRole('button', { name: 'Pair one way' }).click();
    const made = dialog.getByTestId('pair-made');
    await expect(made).toContainText('This device can use that one, but not the other way round until Others may use this device is on here');
    await expect(made).not.toContainText('each other');
    const done = (await dialog.getByRole('button', { name: 'Done' }).boundingBox())!;
    const box = (await dialog.boundingBox())!;
    expect(box.x + box.width - done.x - done.width).toBeLessThan(28); // bottom right, as Pair before it
    await dialog.getByRole('button', { name: 'Done' }).click();
    await expect(details(page).getByTestId('worker-both')).toContainText('It cannot use this device');
    await expect(share).toHaveAttribute('aria-checked', 'false');

    await wall(page, 'ask');
    await ask('third-box.example');
    await dialog.getByRole('button', { name: 'Continue' }).click();
    await expect(made).toHaveText('You may use each other.');
    await dialog.getByRole('button', { name: 'Done' }).click();
    await expect(share).toHaveAttribute('aria-checked', 'true');
    for (let left = 1; left >= 0; left--) {
      await paired.locator('.pick').first().click();
      await details(page).getByTestId('worker-remove').click();
      await expect(paired).toHaveCount(left);
    }
    await share.click();
    await wall(page, null);
  });

  test('a serve that takes the address only at its start gets the setting to copy', async ({ page }) => {
    await without(page, 'workers');
    await hardware(page);
    await page.getByRole('button', { name: 'Add device' }).click();
    const dialog = page.getByRole('dialog', { name: 'Add device' });
    await expect(dialog.locator('pre')).toHaveText('RUSHES_REMOTE_URL=http://computer:8477');
    await dialog.getByLabel('Address').fill('gpu-box.example:8477');
    await expect(dialog.locator('pre')).toHaveText('RUSHES_REMOTE_URL=http://gpu-box.example:8477');
    await expect(dialog.getByRole('button', { name: 'Show a code there' })).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Close' }).click();
    await device(page, 'worker').getByRole('button', { name: /^Example GPU 24/ }).click();
    await expect(details(page).getByTestId('worker-url')).toBeVisible();
    await expect(details(page).getByRole('button', { name: 'Test connection' })).toHaveCount(0);
  });

  test('a 900 px window: no sideways scroll, and the inspector under the rows', async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 640 });
    await hardware(page);
    await device(page, 'nvidia-0').locator('.pick').click();
    await expect(details(page)).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('.hardware, .pane')].every((e) => e.scrollWidth <= e.clientWidth))).toBe(true);
    expect((await details(page).boundingBox())!.y).toBeGreaterThan((await devices(page).boundingBox())!.y + 200);
  });
});

test.describe('settings', () => {
  const parts = (page: Page) => page.getByRole('navigation', { name: 'Settings' });
  const SECTIONS = ['General', 'Account', 'Appearance', 'AI services', 'Local models', 'Plugins', 'Updates', 'Notices', 'Shortcuts', 'Advanced'];

  test('the parts in a list on the left, the open part as 44 px rows in a form of at most 640 px', async ({ page }) => {
    await page.goto('#/settings');
    await expect(parts(page).getByRole('link')).toHaveText(SECTIONS);
    await expect(parts(page).getByRole('link', { name: 'General' })).toHaveAttribute('aria-current', 'page');
    await expect(page.getByRole('heading', { name: /General$/, level: 1 })).toBeVisible();
    const form = (await page.locator('.form').boundingBox())!;
    expect(form.width).toBeLessThanOrEqual(640);
    // The public-domain credit includes a multiline attribution below the four controls.
    const credits = page.locator('.set-row').filter({ hasText: 'Studio credits' });
    await expect(credits.getByRole('link', { name: 'View credits' })).toBeVisible();
    const rows = page.locator('.set-row').filter({ hasNotText: 'Studio credits' });
    await expect(rows).toHaveCount(4);
    for (const box of await rows.evaluateAll((els) => els.map((e) => { const r = e.getBoundingClientRect(); const c = e.lastElementChild!.getBoundingClientRect(); return { h: r.height, left: e.firstElementChild!.getBoundingClientRect().x - r.x, right: r.right - c.right }; }))) {
      expect(box).toEqual({ h: 44, left: 0, right: 0 }); // the label starts the row, the control ends it
    }
    // help is a 12 px muted line under the label
    const help = await rows.first().locator('small').evaluate((e) => { const s = getComputedStyle(e); const probe = document.createElement('i'); probe.style.color = 'var(--c-muted)'; document.body.append(probe); const muted = getComputedStyle(probe).color; probe.remove(); return [s.fontSize, s.color === muted, e.getBoundingClientRect().y > e.previousElementSibling!.getBoundingClientRect().y]; });
    expect(help).toEqual(['12px', true, true]);
    await expect(page.locator('#app .btn.primary:visible')).toHaveCount(0);

    // the arrow keys move along the parts
    await parts(page).getByRole('link', { name: 'General' }).focus();
    await page.keyboard.press('ArrowDown');
    await expect(page).toHaveURL(/#\/settings\/account$/);
    await page.keyboard.press('ArrowDown');
    await expect(page).toHaveURL(/#\/settings\/appearance$/);
    await expect(parts(page).getByRole('link', { name: 'Appearance' })).toBeFocused();
    await expect(page.getByRole('heading', { name: /Appearance$/, level: 1 })).toBeVisible();
    await page.keyboard.press('End');
    await expect(page).toHaveURL(/#\/settings\/advanced$/);
    // the devices have their own screen
    await page.goto('#/settings');
    await page.getByRole('link', { name: 'Open Hardware' }).click();
    await expect(page).toHaveURL(/#\/hardware$/);
  });

  test('every part fits a 900 x 640 window without a sideways scroll', async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 640 });
    for (const id of ['', '/account', '/appearance', '/ai', '/models', '/plugins', '/updates', '/notices', '/shortcuts', '/advanced']) {
      await page.goto(`#/settings${id}`);
      await expect(page.locator('.form > #settings-title')).toBeVisible();
      if (id === '/ai') await expect(page.locator('[data-service="local"]')).toBeVisible();
      if (id === '/shortcuts') await expect(page.locator('[data-shortcut="review.keep"]')).toBeVisible();
      const fits = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('.settings, .pane, .parts')].every((e) => e.scrollWidth <= e.clientWidth));
      expect(fits, `settings${id}`).toBe(true);
    }
  });

  test('Appearance: the theme as three pictures side by side, then density, contrast and motion', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('#/settings/appearance');
    const themes = page.getByRole('radiogroup', { name: 'Theme' }).getByRole('radio');
    await expect(themes).toHaveText(['System', 'Dark', 'Light']);
    const boxes = await themes.evaluateAll((els) => els.map((e) => { const r = e.getBoundingClientRect(); return { y: Math.round(r.y), w: Math.round(r.width), mini: !!e.querySelector('.mini .half') }; }));
    expect(new Set(boxes.map((b) => b.y)).size).toBe(1);
    expect(new Set(boxes.map((b) => b.w)).size).toBe(1);
    expect(boxes.every((b) => b.mini)).toBe(true);
    // the pictures are in each theme's own colours, whatever the theme of the page
    const surfaces = await page.locator('.mini .half').evaluateAll((els) => els.map((e) => getComputedStyle(e).backgroundColor));
    expect(surfaces).toHaveLength(4);
    expect(surfaces[0]).toBe(surfaces[2]);
    expect(surfaces[1]).toBe(surfaces[3]);
    expect(surfaces[0]).not.toBe(surfaces[1]);
    await expect(page.getByRole('radiogroup', { name: 'Density' }).getByRole('radio')).toHaveText(['Compact', 'Comfortable']);
    await expect(page.getByRole('switch', { name: 'Higher contrast' })).toHaveAttribute('aria-checked', 'false');
    await expect(page.getByRole('switch', { name: 'Reduce motion' })).toHaveAttribute('aria-checked', 'false'); // follows the system

    await themes.nth(2).click();
    await page.getByRole('radiogroup', { name: 'Density' }).getByRole('radio', { name: 'Comfortable' }).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await page.goto('#/settings/advanced');
    await page.getByRole('button', { name: 'Reset appearance' }).click();
    expect(await page.evaluate(() => ['data-theme', 'data-density'].map((a) => document.documentElement.hasAttribute(a)))).toEqual([false, false]);
    await expect(page.getByRole('button', { name: 'Reset appearance' })).toBeDisabled();
  });

  test('AI services: a row per service with what it is sent and a switch', async ({ page }) => {
    await page.goto('#/settings/ai');
    const row = (id: string) => page.locator(`[data-service="${id}"]`);
    await expect(row('local').locator('img[data-product="ollama"]')).toHaveAttribute('alt', '');
    await expect(row('provider:openai').locator('img[data-product]')).toHaveCount(0);
    const sends = row('local').locator('.sends');
    await expect(sends).toHaveText('Sends text only');
    expect(await sends.evaluate((e) => [getComputedStyle(e).fontSize, !!e.querySelector('svg')])).toEqual(['12px', true]);
    const local = page.getByRole('switch', { name: 'Use Local model server' });
    await expect(local).toHaveAttribute('aria-checked', 'true');
    // off is "No AI"
    await local.click();
    await expect(row('none')).toContainText('In use');
    await expect(local).toHaveAttribute('aria-checked', 'false');
    await local.click();
    await expect(row('local')).toContainText('In use');
    // a provider asks for its model first
    const openai = page.getByRole('switch', { name: 'Use OpenAI API' });
    await openai.click();
    await expect(page.getByLabel('Model name')).toBeFocused();
    await page.getByLabel('Model name').fill('demo-large');
    await page.getByRole('button', { name: 'Use OpenAI API', exact: true }).click();
    await expect(row('provider:openai')).toContainText('In use');
    await expect(openai).toHaveAttribute('aria-checked', 'true');
    await expect(local).toHaveAttribute('aria-checked', 'false');
    // one that is not ready cannot be turned on: its row says what to do first
    const missing = page.getByRole('switch', { name: 'Use Anthropic API' });
    await expect(missing).toHaveAttribute('aria-disabled', 'true');
    await missing.click({ force: true });
    await expect(missing).toHaveAttribute('aria-checked', 'false');
    await expect(row('provider:anthropic').getByRole('button', { name: 'Install: Anthropic API' })).toBeVisible();
    await local.click();
    await expect(row('local')).toContainText('In use');
  });

  test('Local models can be installed, paused and tested without replacing a choice', async ({ page }) => {
    await page.goto('#/settings/models');
    const job = page.locator('[data-job=speech]');
    await job.getByRole('button', { name: /Change/ }).press('Enter');
    await job.getByRole('combobox').selectOption({ index: 1 });
    await job.getByRole('button', { name: 'Install only' }).click();
    await expect(job.getByRole('progressbar')).toBeVisible();
    await job.getByRole('button', { name: 'Pause' }).click();
    await expect(job.getByRole('status')).toContainText('paused');
    await job.getByRole('button', { name: 'Resume' }).click();
    await expect(job.getByRole('status')).toContainText('passed its test', { timeout: 15000 });
    await expect(job).not.toContainText('Your choice is');
    await job.getByRole('button', { name: 'Use this model' }).click();
    await expect(job).toContainText('Your choice is Base English');
    await job.getByRole('button', { name: 'Always use the recommended one' }).click();
    await expect(job).not.toContainText('Your choice is');
    await expect(job.locator('.choice')).toContainText('Small English');
  });

  test('Local models: where they run, and the test of the choices', async ({ page }) => {
    await page.goto('#/settings/models');
    await expect(page.locator('.set-row').first()).toContainText('Example GPU 16 and Example GPU 24 (other device)');
    await expect(page.locator('.set-row').nth(1)).toContainText('Local model server');
    await page.getByRole('button', { name: 'Run the test' }).click();
    await expect(page.locator('.check li')).toHaveCount(4);
    await expect(page.locator('.check li').first()).toContainText('Model calculation');
    await expect(page.getByText(/exporting a 10-minute 1080p video takes about/)).toBeVisible();
    await expect(page.getByRole('button', { name: 'Test again' })).toBeVisible();
  });

  test('Shortcuts: every screen\'s keys from the registry, a search, and a key changed from the keyboard', async ({ page }) => {
    await page.goto('#/settings/shortcuts');
    const row = (id: string) => page.locator(`[data-shortcut="${id}"]`);
    // the Review screen is not open: its commands are listed all the same
    await expect(row('review.keep').locator('kbd')).toHaveText(['A']);
    await expect(row('palette.toggle').locator('kbd')).toHaveText(['Ctrl+K']);
    await expect(row('review.frame')).toContainText('Fixed');
    await expect(row('review.frame').getByRole('button')).toHaveCount(0);
    const all = await page.locator('[data-shortcut]').count();
    expect(all).toBeGreaterThan(40);
    await page.getByRole('searchbox', { name: 'Search shortcuts' }).fill('keep dec');
    await expect(page.locator('[data-shortcut]')).toHaveCount(1);
    await page.getByRole('searchbox', { name: 'Search shortcuts' }).fill('ctrl+s');
    await expect(row('review.save')).toBeVisible();
    await page.getByRole('searchbox', { name: 'Search shortcuts' }).fill('');
    await expect(page.locator('[data-shortcut]')).toHaveCount(all);

    // change one with the keyboard only: Enter on Change, then the key
    const change = page.getByRole('button', { name: 'Change the shortcut of Go to projects' });
    await change.focus();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('button', { name: /^Press the new keys for Go to projects/ })).toBeFocused();
    await page.keyboard.press('Escape'); // cancels, and closes nothing else
    await expect(change).toBeFocused();
    await expect(row('nav.projects').locator('kbd')).toHaveText(['G']);
    await page.keyboard.press('Enter');
    await page.keyboard.press('y');
    await expect(row('nav.projects').locator('kbd')).toHaveText(['Y']);
    await expect(change).toBeFocused();
    await expect(page).toHaveURL(/#\/settings\/shortcuts$/); // the key was the answer, not a command
    await page.keyboard.press('g');
    await expect(page).toHaveURL(/#\/settings\/shortcuts$/);
    await page.keyboard.press('y');
    await expect(page).toHaveURL(/#\/$/);

    // it is kept, and the shortcut sheet says the same
    await page.goto('#/settings/shortcuts');
    await page.reload();
    await expect(row('nav.projects').locator('kbd')).toHaveText(['Y']);
    await page.keyboard.press('Shift+?');
    await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' }).locator('[data-command="nav.projects"] kbd')).toHaveText(['Y']);
    await page.keyboard.press('Escape');

    // a key another command has is asked about before it is taken
    await page.getByRole('button', { name: 'Change the shortcut of Keyboard shortcuts' }).click();
    await page.keyboard.press('y');
    await expect(row('help.shortcuts').getByRole('alert')).toContainText('is “Go to projects”');
    await row('help.shortcuts').getByRole('button', { name: 'Use it here' }).click();
    await expect(row('help.shortcuts').locator('kbd')).toHaveText(['Y']);
    await expect(row('nav.projects')).toContainText('None');
    await row('nav.projects').getByRole('button', { name: 'Reset the shortcut of Go to projects' }).click();
    await expect(row('nav.projects').locator('kbd')).toHaveText(['G']);
    await page.getByRole('button', { name: 'Reset all' }).click();
    await expect(row('help.shortcuts').locator('kbd')).toHaveText(['?']);
    // Saved as "no change" rather than removed, so keys an older launch left in its storage stay gone.
    expect(await page.evaluate(() => localStorage.getItem('rushes.keys'))).toBe('{}');
    await expect(page.getByRole('button', { name: 'Reset all' })).toBeDisabled();
  });

  test('a changed key works on its screen, and Advanced puts every key back', async ({ page }) => {
    await page.goto('#/settings/shortcuts');
    await page.getByRole('button', { name: 'Change the shortcut of Outputs: everything the run made' }).click();
    await page.keyboard.press('9');
    await expect(page.locator('[data-shortcut="view.outputs"] kbd')).toHaveText(['9']);
    await page.goto('#/take/sample-take/talking-head/run');
    await expect(page.getByTestId('project-name')).toBeVisible();
    await page.keyboard.press('3');
    await expect(page).toHaveURL(/\/run$/);
    await page.keyboard.press('9');
    await expect(page).toHaveURL(/\/outputs$/);
    await page.goto('#/settings/advanced');
    await expect(page.locator('.set-row').filter({ hasText: 'Shortcuts' })).toContainText('1 changed.');
    await page.getByRole('button', { name: 'Reset shortcuts' }).click();
    await expect(page.locator('.set-row').filter({ hasText: 'Shortcuts' })).toContainText('Every shortcut has its own keys.');
    await expect(page.getByRole('link', { name: 'Run setup again' })).toHaveAttribute('href', '#/setup');
  });

  test('a serve without the AI screen or the setup lists the parts it has', async ({ page }) => {
    await without(page, 'ai_services', 'setup');
    await page.goto('#/ai');
    await expect(parts(page).getByRole('link')).toHaveText(['General', 'Account', 'Appearance', 'Updates', 'Notices', 'Shortcuts', 'Advanced']);
    await expect(page.getByRole('heading', { name: /General$/, level: 1 })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Hardware' })).toHaveCount(0);
  });
});

test('while nobody collects usage reports the settings say so, and no notice opens', async ({ page }) => {
  await page.goto('');
  await expect(page.getByRole('button', { name: 'New project' }).first()).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.goto('#/settings');
  const block = page.getByRole('region', { name: 'Usage reports' });
  await expect(block).toContainText('Not switched on yet. Nobody collects reports, so nothing is sent.');
  await block.getByRole('switch').click();
  await expect(block.getByRole('switch')).toHaveAttribute('aria-checked', 'false');
});
