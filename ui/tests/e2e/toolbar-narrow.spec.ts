import { expect, test, type Page } from '@playwright/test';

// The project's toolbar in a narrow window (#1018): it wraps. Where you are can be read, nothing lies on anything else,
// nothing is cut off the page, and no page scrolls sideways.
const LONG = 'The countdown the camera watches over the sea at five in am'; // 59 letters
const PAGE = (view: string) => `#/take/sample-take/talking-head/${view}`;

async function named(page: Page) {
  await page.goto(PAGE('run'));
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await page.getByRole('menuitem', { name: 'Rename project' }).click();
  const box = page.getByRole('dialog').getByRole('textbox');
  await box.fill(LONG);
  await box.press('Enter');
  await expect(page.getByTestId('project-name')).toHaveText(LONG);
}

/** What is wrong with the toolbar, in words; empty when all is well. */
const faults = (page: Page) => page.evaluate(() => {
  const bar = document.querySelector('.toolbar')!;
  const said: string[] = [];
  const name = document.querySelector<HTMLElement>('[data-testid=project-name]')!;
  const shown = [...bar.querySelectorAll<HTMLElement>('.lead > button, .crumb > *, .sw .cur > *, .centre button, .trail > *')].filter((e) => {
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  });
  const what = (e: Element) => e.getAttribute('aria-label') || e.textContent!.trim().slice(0, 30) || e.className.toString();
  for (const [i, a] of shown.entries()) {
    const p = a.getBoundingClientRect();
    if (p.left < -1 || p.right > innerWidth + 1) said.push(`${what(a)} is off the page`);
    for (const b of shown.slice(i + 1)) {
      if (a.contains(b) || b.contains(a)) continue;
      const q = b.getBoundingClientRect();
      if (Math.min(p.right, q.right) - Math.max(p.left, q.left) > 1 && Math.min(p.bottom, q.bottom) - Math.max(p.top, q.top) > 1) said.push(`${what(a)} lies on ${what(b)}`);
    }
  }
  const lines = Math.round(name.getBoundingClientRect().height / parseFloat(getComputedStyle(name).lineHeight));
  if (lines > 2) said.push(`the name takes ${lines} lines`);
  if (name.getBoundingClientRect().width < 100) said.push(`the name has ${Math.round(name.getBoundingClientRect().width)} px`);
  const style = bar.querySelector<HTMLElement>('.sw .p');
  if (style?.checkVisibility() && style.scrollWidth > style.clientWidth + 1) said.push(`the style is cut to ${style.clientWidth} of ${style.scrollWidth} px`);
  if (document.documentElement.scrollWidth > innerWidth) said.push('the page scrolls sideways');
  return said;
});

test('a long project name: two lines at most, and nothing lies on anything else', async ({ page }) => {
  await named(page);
  for (const view of ['review', 'run', 'outputs']) {
    for (const width of [320, 393, 600, 700, 820, 1024, 1280]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto(PAGE(view));
      if (width === 320) {
        await expect(page.getByTestId('project-name')).toHaveCSS('white-space', 'nowrap');
        await expect(page.getByTestId('project-name')).toHaveCSS('text-overflow', 'ellipsis');
      }
      await expect(page.getByTestId('project-name')).toHaveText(LONG);
      if (view === 'review') await expect(page.getByRole('button', { name: /^Apply/ })).toBeVisible();
      await expect.poll(() => faults(page), { message: `${view} at ${width}` }).toEqual([]);
    }
  }
  // a name that is cut ends in "…", and all of it is there for a screen reader and in the project's menu
  await page.setViewportSize({ width: 393, height: 852 });
  const name = page.getByTestId('project-name');
  expect(await name.evaluate((e) => e.scrollHeight > e.clientHeight && getComputedStyle(e).webkitLineClamp === '2')).toBe(true);
  expect(await page.getByRole('navigation', { name: 'Project', exact: true }).ariaSnapshot()).toContain(LONG);
  await page.getByRole('button', { name: 'More: cancel run, output folder, shortcuts' }).click();
  await expect(page.getByRole('menu').getByText(LONG)).toBeVisible();
});

test('with text at 200 % the buttons go under the name', async ({ page }) => {
  await named(page);
  await page.setViewportSize({ width: 393, height: 852 });
  await page.goto(PAGE('run'));
  await expect(page.getByTestId('project-name')).toHaveText(LONG);
  await page.evaluate(() => {
    const all = [...document.querySelectorAll<HTMLElement>('.toolbar, .toolbar *')].filter((e) => !(e instanceof SVGElement));
    const was = all.map((e) => [parseFloat(getComputedStyle(e).fontSize), parseFloat(getComputedStyle(e).lineHeight)]);
    all.forEach((e, i) => { e.style.fontSize = `${was[i][0] * 2}px`; if (was[i][1]) e.style.lineHeight = `${was[i][1] * 2}px`; });
  });
  expect(await faults(page)).toEqual([]);
  const [lead, trail] = await Promise.all(['.lead', '.trail'].map((c) => page.locator(`.toolbar ${c}`).boundingBox()));
  expect(trail!.y).toBeGreaterThanOrEqual(lead!.y + lead!.height - 1);
});
