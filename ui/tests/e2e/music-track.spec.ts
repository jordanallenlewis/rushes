import { expect, test } from '@playwright/test';

// #1089: the music of one's own in the inspector: what of the track plays, a handle for its start, its own ending.
test('move where the track starts, or let the video end with it', async ({ page }) => {
  await page.route('**/review-pack*', async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    const id = 'music:0123456789';
    const track = { length: 210, start: 0, end: 20, own_ending: false, wave: Array.from({ length: 120 }, (_, i) => 40 + (i % 5) * 12), steps: ['silent from 40.0 to 65.0 s: cut out'] };
    body.data.sound = [{ id, rev: '01234567', n: 1, kind: 'music', choice: 'my-track.wav', out0: 0, out1: 20, reason: 'audio.music', track }];
    await route.fulfill({ response: res, json: body });
  });
  await page.goto('#/take/sample-take/talking-head/review');
  await page.getByRole('region', { name: 'Decisions', exact: true }).locator('li.dec').filter({ hasText: 'my-track.wav' }).locator('.body').click();
  const start = page.getByRole('slider', { name: 'Where the track starts' });
  await expect(page.getByText('Plays 0:00.0 to 0:20.0 of 3:30.0.')).toBeVisible();
  await expect(page.getByText('silent from 40.0 to 65.0 s: cut out')).toBeVisible();
  await start.fill('15.1');
  await expect(page.getByText('Plays 0:15.1 to 0:35.1 of 3:30.0.')).toBeVisible();
  await expect(page.getByText('start the music at 0:15.1')).toBeVisible();
  const ending = page.getByRole('switch', { name: "End with the track's own ending" });
  await ending.click();
  await expect(ending).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByText('The start is worked out when you apply this.')).toBeVisible();
  await expect(page.getByText('start the music at 0:15.1')).toHaveCount(0);
  await ending.click();
  await expect(page.getByRole('button', { name: 'Apply', exact: true })).toBeDisabled();
});
