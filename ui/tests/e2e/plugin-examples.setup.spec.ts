import { expect, test } from './mock';

test.use({ mock: ['--empty', '--first-setup'], launchOptions: { args: ['--disable-gpu', '--disable-software-rasterizer'] } });

test('setup plays each local plugin example silently, only while visible', async ({ page }) => {
  await page.goto('#/setup');
  const extras = page.getByRole('button', { name: /6\. Extras/ });
  await extras.click();
  const movies = page.locator('[data-plugin] video');
  await expect.poll(() => movies.evaluateAll(videos => videos.flatMap(v =>
    v instanceof HTMLVideoElement && v.muted && !v.paused && v.currentTime > 0 && v.loop
      ? [new URL(v.currentSrc).pathname.split('/').pop()] : [],
  ).sort())).toEqual(['bloodshot.webm', 'cinetic.webm', 'hyperframes.webm']);

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect.poll(() => movies.evaluateAll(videos => videos.every(v => v instanceof HTMLVideoElement && v.paused))).toBe(true);
  await page.reload();
  await extras.click();
  const first = page.locator('[data-plugin="graphics/cinetic"] video');
  await expect(first).toHaveJSProperty('paused', true);
  await expect(first).toHaveAttribute('poster', /cinetic\.webp/);
  await page.getByRole('button', { name: 'Play the Cinetic example' }).press('Enter');
  await expect(first).toHaveJSProperty('paused', false);
  await page.getByRole('button', { name: 'Pause the Cinetic example' }).press('Space');
  await expect(first).toHaveJSProperty('paused', true);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.setViewportSize({ width: 390, height: 600 });
  const last = page.locator('[data-plugin="graphics/bloodshot"] video');
  await last.scrollIntoViewIfNeeded();
  await expect(last).toHaveJSProperty('paused', false);
  await first.scrollIntoViewIfNeeded();
  await expect(last).toHaveJSProperty('paused', true);
  await expect(first).toHaveJSProperty('paused', true);
});
