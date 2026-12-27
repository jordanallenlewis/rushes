import { expect, test, type Page } from '@playwright/test';

// A census of what is on screen, screen by screen and in both themes at 1920 x 1080: every text size, corner radius
// and control height is one of the scale's, every colour is a token of the theme on screen, and a screen has one
// primary action. The laptop checks also compare pages and hit-test the last row above the footer.

test.use({ viewport: { width: 1920, height: 1080 } });

const T = 'take/sample-take/talking-head';
interface Screen { name: string; hash: string; ready: (page: Page) => Promise<unknown>; then?: (page: Page) => Promise<unknown> }
const SCREENS: Screen[] = [
  { name: 'projects', hash: '#/', ready: (p) => expect(p.locator('article[data-take]').first()).toBeVisible() },
  { name: 'new project', hash: '#/new', ready: (p) => expect(p.getByRole('heading', { level: 1 })).toBeVisible() },
  { name: 'first run', hash: '#/setup', ready: (p) => expect(p.getByRole('dialog')).toBeVisible() },
  { name: 'settings, general', hash: '#/settings/general', ready: (p) => expect(p.getByRole('heading', { name: 'General' })).toBeVisible() },
  { name: 'settings, appearance', hash: '#/settings/appearance', ready: (p) => expect(p.getByRole('radio', { name: /System/ })).toBeVisible() },
  { name: 'settings, AI services', hash: '#/settings/ai', ready: (p) => expect(p.locator('[data-service="local"]')).toBeVisible() },
  { name: 'settings, models', hash: '#/settings/models', ready: (p) => expect(p.getByRole('heading', { name: 'Models' })).toBeVisible() },
  { name: 'settings, shortcuts', hash: '#/settings/shortcuts', ready: (p) => expect(p.locator('[data-shortcut]').first()).toBeVisible() },
  { name: 'settings, advanced', hash: '#/settings/advanced', ready: (p) => expect(p.getByRole('heading', { name: 'Advanced' })).toBeVisible() },
  { name: 'hardware', hash: '#/hardware', ready: (p) => expect(p.locator('[data-device]').first()).toBeVisible() },
  { name: 'profiles', hash: '#/profiles', ready: (p) => expect(p.getByTestId('sample-status')).toContainText('rendered') },
  { name: 'profiles, a copy with its keys', hash: '#/profiles/vlog', ready: (p) => expect(p.getByRole('button', { name: 'Duplicate to edit' })).toBeVisible(),
    then: async (p) => { await p.getByRole('button', { name: 'Duplicate to edit' }).click(); const keys = p.getByRole('switch', { name: /^Show keys/ }); if ((await keys.getAttribute('aria-checked')) !== 'true') await keys.click(); await p.getByRole('tab', { name: 'Questions' }).click(); await expect(p.locator('[data-question]').first()).toBeVisible(); } },
  { name: 'run', hash: `#/${T}/run`, ready: (p) => expect(p.getByRole('slider', { name: /^Scrub rendered/ })).toBeVisible() },
  { name: 'review', hash: `#/${T}/review`, ready: (p) => expect(p.locator('.viewer video, .viewer img').first()).toBeVisible() },
  { name: 'outputs', hash: `#/${T}/outputs`, ready: (p) => expect(p.getByRole('navigation', { name: 'Outputs' }).getByRole('button').first()).toBeVisible() },
  { name: 'command palette', hash: '#/hardware', ready: (p) => expect(p.locator('[data-device]').first()).toBeVisible(),
    then: async (p) => { await p.keyboard.press('Control+k'); await expect(p.getByRole('dialog', { name: 'Command palette' })).toBeVisible(); } },
  { name: 'shortcut sheet', hash: '#/', ready: (p) => expect(p.locator('article[data-take]').first()).toBeVisible(),
    then: async (p) => { await p.keyboard.press('?'); await expect(p.getByRole('dialog').first()).toBeVisible(); } },
];

interface Census { fonts: Record<string, string[]>; radii: Record<string, string[]>; heights: Record<string, string[]>; colours: Record<string, string[]>; primaries: string[] }
const census = (page: Page) =>
  page.evaluate(() => {
    const FONT = [11, 12, 13, 15, 18, 22, 28];
    const RADII = ['0px', '3px', '5px', '8px', '12px', '50%'];
    const HEIGHTS = [24, 28, 32, 44];
    const classes = (el: Element | null) => (el ? [...el.classList].filter((c) => !c.startsWith('svelte-')).join('.') : '');
    const name = (el: Element) => `${el.tagName.toLowerCase()}.${classes(el)} in .${classes(el.parentElement)}`;
    const seen = (el: Element) => {
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth;
    };
    // every colour the theme on screen defines, as the browser writes it
    const tokens = new Set<string>(['rgba(0, 0, 0, 0)']);
    const probe = document.createElement('i');
    // with reduced motion every property has a 0.01 ms transition: without this the colour read is the one before
    probe.style.setProperty('transition', 'none', 'important');
    document.body.append(probe);
    for (const sheet of document.styleSheets) {
      for (const rule of sheet.cssRules) {
        const style = (rule as CSSStyleRule).style;
        if (!style) continue;
        for (const prop of style) if (prop.startsWith('--c-')) { probe.style.color = `var(${prop})`; tokens.add(getComputedStyle(probe).color); }
      }
    }
    probe.remove();
    // a tint mixed from two tokens is written as a colour function; the pictures of the three themes are drawn in
    // each theme's own colours, what lies over the video keeps its colours in both themes, and a swatch shows a
    // colour the person chose for their videos
    const themed = (colour: string, el: Element) => tokens.has(colour) || /^(?:oklch|oklab|color)\(/.test(colour) || !!el.closest('.mini, .stack, .viewer, video, .swatch');
    const out: Census = { fonts: {}, radii: {}, heights: {}, colours: {}, primaries: [] };
    const note = (map: Record<string, string[]>, key: string, el: Element) => { const list = (map[key] ??= []); const n = name(el); if (list.length < 3 && !list.includes(n)) list.push(n); };
    for (const el of document.querySelectorAll('body *')) {
      if (!seen(el) || el.closest('svg')) continue;
      const s = getComputedStyle(el);
      if ([...el.childNodes].some((n) => n.nodeType === 3 && n.textContent!.trim())) {
        if (!FONT.includes(parseFloat(s.fontSize))) note(out.fonts, s.fontSize, el);
        if (!themed(s.color, el)) note(out.colours, `text ${s.color}`, el);
      }
      for (const r of [s.borderTopLeftRadius, s.borderTopRightRadius, s.borderBottomLeftRadius, s.borderBottomRightRadius]) if (!RADII.includes(r)) note(out.radii, r, el);
      if (el.matches('.btn, .input, .seg, .chip')) { const h = Math.round(el.getBoundingClientRect().height); if (!HEIGHTS.includes(h)) note(out.heights, `${h}px`, el); }
      if (!themed(s.backgroundColor, el)) note(out.colours, `background ${s.backgroundColor}`, el);
      if (parseFloat(s.borderTopWidth) > 0 && !themed(s.borderTopColor, el)) note(out.colours, `border ${s.borderTopColor}`, el);
      if (el.matches('.btn.primary')) out.primaries.push(el.textContent!.trim());
    }
    return out;
  });

const pagesWithHeads = ['#/', '#/profiles', '#/hardware', '#/settings', '#/styles', '#/new', '#/new/sample-take'];

test('phone heads start at the same inset with a single line of facts', async ({ browser }, info) => {
  const page = await browser.newPage({ baseURL: info.project.use.baseURL, viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  for (const hash of pagesWithHeads) {
    await page.goto(hash);
    const head = page.locator('.page-head');
    await expect(head.locator('.btn.primary'), hash).toBeInViewport({ ratio: 1 });
    const title = (await head.locator('h1').boundingBox())!;
    const bar = (await page.locator('.toolbar').boundingBox())!;
    expect([title.x, title.y, title.height], hash).toEqual([16, bar.y + bar.height + 16, 28]);
    expect((await head.locator('.facts').boundingBox())!.height, hash).toBe(18);
  }
  await page.close();
});

for (const scheme of ['dark', 'light'] as const) {
  test(`the same title, facts and one action start every page at 1280 · ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    for (const hash of pagesWithHeads) {
      await page.goto(hash);
      const title = page.getByRole('heading', { level: 1 });
      const head = page.locator('.page-head');
      await expect(title, hash).toHaveCount(1);
      await expect(head.locator('.btn.primary'), hash).toBeVisible();
      await expect(page.locator('.btn.primary:visible'), hash).toHaveCount(1);
      await expect(title).toHaveCSS('font-size', '22px');
      await expect(title).toHaveCSS('font-weight', '650');
      const h = (await title.boundingBox())!;
      const bar = (await page.locator('.toolbar').boundingBox())!;
      expect([h.x, h.y, h.height], hash).toEqual([bar.x + 24, bar.y + bar.height + 24, 28]);
      const facts = head.locator('.facts');
      await expect(facts).toHaveCSS('font-size', '13px');
      const f = (await facts.boundingBox())!;
      expect([f.x, f.y, f.height], hash).toEqual([h.x, h.y + h.height + 4, 18]);
      if (hash === '#/hardware') {
        const device = page.locator('[data-device] .name').first();
        await expect(device).toBeVisible();
        expect((await device.boundingBox())!.x).toBe(h.x);
      }
    }
    const more = page.locator('.new-project .more > summary');
    await expect(page.getByRole('radio', { name: /Talking head/ })).toBeVisible();
    await expect(more).toBeInViewport({ ratio: 1 });
    const r = (await more.boundingBox())!;
    expect(r.y + r.height).toBeLessThanOrEqual((await page.locator('.nav').boundingBox())!.y);
    await more.click({ trial: true });
  });

  test(`Review keeps both names and one row of tools beside a large picture at 1280 · ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    await page.goto(`#/${T}/review`);
    const stage = page.locator('.viewer .stage');
    await expect(stage).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    for (const name of ['.crumb .here', '.cur .p']) {
      await expect(page.locator(name)).toBeVisible();
      expect(await page.locator(name).evaluate(e => e.scrollWidth <= e.clientWidth), name).toBe(true);
    }
    expect((await page.locator('.dl').boundingBox())!.width).toBe(360);
    const filters = await page.locator('.dl .filters button').evaluateAll(els => els.map(e => e.getBoundingClientRect().top));
    expect(new Set(filters).size).toBe(1);
    const controls = page.locator('.viewer .ctrl');
    await expect(controls).toHaveCSS('height', '40px');
    for (const name of ['Play', 'Add note', 'Look']) await expect(controls.getByRole('button', { name, exact: true })).toBeVisible();
    const picture = (await stage.boundingBox())!;
    expect(picture.width).toBeGreaterThanOrEqual(780);
    expect(picture.height).toBeGreaterThanOrEqual(439);
    await expect(page.locator('.viewer')).toHaveCSS('background-color', 'rgb(11, 12, 15)');
    await page.getByRole('button', { name: 'Show the inspector' }).click();
    await page.getByRole('tab', { name: 'Agent', exact: true }).click();
    const panel = (await page.locator('.inspector').boundingBox())!;
    for (const el of [stage, controls, page.locator('.tl')]) {
      const box = (await el.boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(panel.x);
    }
    await page.getByRole('tab', { name: 'Decisions', exact: true }).click();
    await page.locator('li.dec .body').first().click();
    await expect(page.getByLabel('Selected decision')).toBeVisible();
    for (const [view, surround] of [['run', '.preview'], ['outputs', '.player .stage']]) {
      await page.goto(`#/${T}/${view}`);
      await expect(page.locator(surround)).toHaveCSS('background-color', 'rgb(11, 12, 15)');
      await expect(page.locator('.player .ctrl')).toBeVisible();
      await expect(page.locator('video[controls]')).toHaveCount(0);
    }
  });

  test(`every screen keeps to the scales and the ${scheme} theme's tokens, with one primary action`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    const wrong: Record<string, unknown> = {};
    for (const screen of SCREENS) {
      await page.goto(screen.hash);
      await page.reload(); // each screen starts from nothing: no dialog or draft of the screen before
      await screen.ready(page);
      await screen.then?.(page);
      await page.waitForTimeout(250); // pop-in animations end
      expect(await page.evaluate(() => document.documentElement.dataset.theme ?? matchMedia('(prefers-color-scheme: light)').matches)).toBe(scheme === 'light');
      const got = await census(page);
      const found: Record<string, unknown> = {};
      for (const key of ['fonts', 'radii', 'heights', 'colours'] as const) if (Object.keys(got[key]).length) found[key] = got[key];
      if (got.primaries.length > 1) found.primaries = got.primaries;
      if (Object.keys(found).length) wrong[screen.name] = found;
      await page.keyboard.press('Escape');
    }
    expect(wrong).toEqual({});
  });
}
