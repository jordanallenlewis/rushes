import { expect, test } from '@playwright/test';

// The mock lists one service in each state (mock/server.mjs aiServices): a local server in use, a provider without its
// library, one with a key and no model, stand-in agent programs signed in, signed out, broken and not installed.
test('the AI services screen lists every kind the same way, with what each sends', async ({ page }) => {
  await page.goto('');
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Settings' }).click();
  await expect(page).toHaveURL(/#\/settings$/);
  await page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'AI services' }).click();
  await expect(page).toHaveURL(/#\/settings\/ai$/);
  await expect(page.getByRole('heading', { name: 'AI services', level: 2 })).toBeVisible();
  const current = page.getByRole('region', { name: /In use for/ });
  await expect(current).toContainText('Local model server');
  await expect(current).toContainText('Sends text only');

  const row = (id: string) => page.locator(`[data-service="${id}"]`);
  await expect(row('none')).toContainText('Sends nothing');
  await expect(row('local')).toContainText('In use');
  await expect(row('provider:anthropic')).toContainText('Not installed');
  await expect(row('provider:openai')).toContainText('Key in OPENAI_API_KEY (set)');
  await expect(row('agent:demo-agent')).toContainText('Signed in');
  await expect(row('agent:demo-agent')).toContainText('Sends text and frames');
  await expect(row('agent:other-agent')).toContainText('Signed out');
  await expect(row('agent:broken-agent')).toContainText('Not working');
  // one next step per row; a model service also has its switch
  for (const id of ['none', 'agent:demo-agent', 'agent:other-agent']) await expect(row(id).locator('.act button')).toHaveCount(1);
  for (const id of ['local', 'provider:anthropic', 'provider:openai']) {
    await expect(row(id).locator('.act button:not(.switch)')).toHaveCount(1);
    await expect(row(id).getByRole('switch')).toHaveCount(1);
  }
  await expect(row('local').getByRole('switch')).toHaveAttribute('aria-checked', 'true');
  // not installed: behind a disclosure
  await expect(row('agent:absent-agent')).toBeHidden();
  await page.locator('details.missing summary').click();
  await expect(row('agent:absent-agent')).toContainText('Not installed');
  // no password field, no key anywhere
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
});

test('a test makes one request and says what came back', async ({ page }) => {
  await page.goto('#/ai');
  await page.getByRole('button', { name: 'Test Local model server' }).click();
  await expect(page.locator('[data-service="local"]').getByRole('status')).toHaveText('Answered in 0.4 s: “ready”');
  // a profile that names its own service shows the lines for its file, and can be tested from there
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.goto('#/profiles/podcast-2cam');
  await page.getByRole('button', { name: 'AI services for this profile' }).click();
  await expect(page.locator('#current-title')).toHaveText('In use for Two-camera podcast');
  await page.getByRole('button', { name: 'Use it: OpenAI API' }).click();
  await page.getByRole('button', { name: 'Test OpenAI API' }).click();
  await expect(page.locator('[data-service="provider:openai"]').getByRole('status')).toContainText('Not sent:');
  await page.getByRole('button', { name: 'Use it: No AI' }).click();
  await expect(page.locator('#step-none pre')).toHaveText('[llm]\nprovider = "none"');
});

test('steps open from the keyboard and name the program or variable, never a key', async ({ page }) => {
  await page.goto('#/ai');
  const signin = page.getByRole('button', { name: 'Sign in: other-agent' });
  await signin.focus();
  await expect(signin).toHaveAttribute('aria-expanded', 'false');
  await page.keyboard.press('Enter');
  await expect(signin).toHaveAttribute('aria-expanded', 'true');
  const step = page.locator('#step-agent-other-agent');
  await expect(step).toContainText('never asks for your password');
  await expect(step.locator('pre')).toHaveText('other-agent');
  // a signed-in agent program: its test is inside the step, which says what text steps send and names the terms check
  await expect(page.getByRole('button', { name: 'Test demo-agent' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Use it: demo-agent' }).click();
  await expect(page.locator('#step-agent-demo-agent')).toContainText('never pictures');
  await expect(page.locator('#step-agent-demo-agent')).toContainText('#589');
});

test('each editing job goes to the services you allow, and saved choices come back', async ({ page }) => {
  await page.goto('#/settings/ai');
  const jobs = page.getByRole('region', { name: 'Who helps with each job' });
  await expect(jobs.getByRole('radio', { name: 'This computer only' })).toBeChecked();
  await expect(jobs.getByText('Services you allow')).toHaveCount(0);
  await jobs.getByRole('radio', { name: 'This computer first' }).check();
  await jobs.getByRole('checkbox', { name: 'Claude Code' }).check();
  await jobs.getByRole('switch', { name: 'Allow frames' }).click();
  await jobs.getByText('Choose per job').click();
  await expect(jobs.getByLabel('Content plan').locator('option')).toHaveText(['Automatic', 'This computer only', 'Claude Code first', 'Off']);
  await expect(jobs.getByLabel('Draft review')).toHaveValue('off');
  await jobs.getByLabel('Titles and description').selectOption('This computer only');
  await expect(jobs.getByRole('button', { name: 'Save job choices' })).toHaveCount(0);
  await expect(page.getByText('Job choices are active')).toBeVisible();
  await page.reload();
  await expect(jobs.getByRole('radio', { name: 'This computer first' })).toBeChecked();
  await expect(jobs.getByRole('checkbox', { name: 'Claude Code' })).toBeChecked();
  await expect(jobs.getByRole('switch', { name: 'Allow frames' })).toHaveAttribute('aria-checked', 'true');
  await jobs.getByText('Choose per job').click();
  await expect(jobs.getByLabel('Titles and description')).toHaveValue('local');
  // one service for everything again: the choices per job are cleared
  await page.locator('[data-service="none"]').getByRole('button').click();
  await expect(page.getByText('Job choices are active')).toHaveCount(0);
});

const askedJobs = (page: import('@playwright/test').Page) => {
  const sent: { mode: string; frames: boolean; services: string[]; pins: Record<string, string> }[] = [];
  page.on('request', (r) => { if (r.url().includes('/api/ai/choose')) sent.push(r.postDataJSON().jobs); });
  return sent;
};

test('a job choice is saved as it is made, beside the row that changed', async ({ page }) => {
  const sent = askedJobs(page);
  await page.goto('#/settings/ai');
  const jobs = page.getByRole('region', { name: 'Who helps with each job' });
  const best = jobs.locator('.pick', { hasText: 'Best available' });
  const where = async () => (await jobs.getByRole('switch', { name: 'Allow frames' }).boundingBox())!.y;
  await jobs.getByRole('radio', { name: 'This computer first' }).click();
  await expect(jobs.locator('.pick', { hasText: 'This computer first' })).toContainText('Saved');
  const before = await where();
  await jobs.getByRole('radio', { name: 'Best available' }).click();
  await expect(best).toContainText('Saved');
  expect(await where()).toBe(before);
  await expect(page.locator('.told')).toHaveCount(1); // only there
  await expect(jobs.getByRole('radio', { name: 'Best available' })).toBeFocused();
  await expect(jobs).toContainText('A service outside this computer gets them only after every frame was scanned for private text.');
  expect(sent.at(-1)).toMatchObject({ mode: 'best', frames: false, services: [] });
  await page.goto('#/');
  await page.goto('#/settings/ai');
  await expect(jobs.getByRole('radio', { name: 'Best available' })).toBeChecked();
  await expect(page.locator('.told')).toHaveCount(0);
});

test('a mode alone allows no service, and "This computer only" clears the ones that were allowed', async ({ page }) => {
  const sent = askedJobs(page);
  await page.goto('#/settings/ai');
  const jobs = page.getByRole('region', { name: 'Who helps with each job' });
  const pick = async (name: string) => { const n = sent.length; await jobs.getByRole('radio', { name }).click(); await expect.poll(() => sent.length).toBeGreaterThan(n); };
  await pick('This computer only');
  await pick('This computer first');
  expect(sent.at(-1)!.services).toEqual([]);
  await jobs.getByRole('checkbox', { name: 'Claude Code' }).check();
  await jobs.getByText('Choose per job').click();
  await jobs.getByLabel('Content plan').selectOption('Claude Code first');
  await expect.poll(() => sent.at(-1)).toMatchObject({ services: ['cli:claude'], pins: { plan: 'cli:claude' } });
  await pick('This computer only');
  expect(sent.at(-1)).toMatchObject({ mode: 'local', services: [], pins: { plan: 'off' } });
  await pick('Best available');
  expect(sent.at(-1)).toMatchObject({ mode: 'best', services: [], pins: { plan: 'off' } });
  await expect(jobs.getByRole('checkbox', { name: 'Claude Code' })).not.toBeChecked();
});

test('choices go one at a time, the last one wins, and one that fails is tried again by itself', async ({ page }) => {
  let going = 0; let most = 0; let fail = false;
  await page.route('**/api/ai/choose?*', async (route) => {
    most = Math.max(most, ++going);
    await new Promise((r) => setTimeout(r, 250));
    going--;
    if (fail) await route.fulfill({ status: 503, body: 'x' }); else await route.continue();
  });
  const sent = askedJobs(page);
  await page.goto('#/settings/ai');
  const jobs = page.getByRole('region', { name: 'Who helps with each job' });
  await jobs.getByRole('radio', { name: 'This computer only' }).click();
  await jobs.getByRole('radio', { name: 'This computer first' }).click();
  await jobs.getByRole('radio', { name: 'Best available' }).click();
  await jobs.getByRole('radio', { name: 'This computer first' }).click();
  await expect(jobs.locator('.pick', { hasText: 'This computer first' })).toContainText('Saved');
  expect(most).toBe(1);
  expect(sent.at(-1)!.mode).toBe('first');
  expect(sent.length).toBeLessThan(4);
  fail = true;
  await jobs.getByRole('radio', { name: 'Best available' }).click();
  await expect(jobs.locator('.pick', { hasText: 'Best available' })).toContainText('Not saved. Trying again');
  fail = false;
  await expect(jobs.locator('.pick', { hasText: 'Best available' })).toContainText('Saved', { timeout: 8000 });
  await expect(jobs.locator('.pick', { hasText: 'Best available' })).not.toContainText('Not saved');
  await page.reload();
  await expect(jobs.getByRole('radio', { name: 'Best available' })).toBeChecked();
});
