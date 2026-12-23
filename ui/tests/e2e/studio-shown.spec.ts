import { expect, test } from '@playwright/test';

// What the desktop app goes by to know that its window is not empty (desktop/core/src/drawn.rs).
test('the studio says that it drew', async ({ page }) => {
  const said = page.waitForRequest((r) => r.url().endsWith('/api/studio/shown') && r.method() === 'POST');
  await page.goto('');
  await said;
  await expect(page.locator('.app')).toBeVisible();
});

test('a studio whose script the browser refuses says nothing', async ({ page }) => {
  let said = false;
  page.on('request', (r) => { said ||= r.url().endsWith('/api/studio/shown'); });
  const refused = page.waitForEvent('console', (m) => m.type() === 'error' && /MIME type/i.test(m.text()));
  // as a server does that takes the type of .js from a wrong entry in the Windows registry
  await page.route('**/*', async (route) => {
    if (route.request().resourceType() !== 'script') return route.continue();
    const answer = await route.fetch();
    return route.fulfill({ response: answer, headers: { ...answer.headers(), 'content-type': 'text/plain' } });
  });
  await page.goto('');
  await refused;
  await page.waitForTimeout(1500);
  expect(await page.locator('#app > *').count()).toBe(0);
  expect(said).toBe(false);
});
