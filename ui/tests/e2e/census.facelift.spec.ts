import { expect, test, type Page } from '@playwright/test';

// A census of what is on screen, screen by screen and in both themes at 1920 x 1080: every text size, corner radius
// and control height is one of the scale's, every colour is a token of the theme on screen, and a screen has one
// primary action (Review: two while a decision is selected, the toolbar's and the inspector's).

test.use({ viewport: { width: 1920, height: 1080 } });

const T = 'take/sample-take/talking-head';
interface Screen { name: string; hash: string; ready: (page: Page) => Promise<unknown>; primaries?: number; then?: (page: Page) => Promise<unknown> }
const SCREENS: Screen[] = [
  { name: 'projects', hash: '#/', ready: (p) => expect(p.locator('article[data-take]').first()).toBeVisible() },
  { name: 'new project', hash: '#/new', ready: (p) => expect(p.getByRole('heading', { level: 1 })).toBeVisible() },
  { name: 'first run', hash: '#/setup', ready: (p) => expect(p.getByRole('dialog')).toBeVisible() },
  { name: 'settings, general', hash: '#/settings/general', ready: (p) => expect(p.getByRole('heading', { name: 'General' })).toBeVisible() },
  { name: 'settings, appearance', hash: '#/settings/appearance', ready: (p) => expect(p.getByRole('radio', { name: /System/ })).toBeVisible() },
  { name: 'settings, AI services', hash: '#/settings/ai', ready: (p) => expect(p.locator('[data-service="local"]')).toBeVisible() },
  { name: 'settings, local models', hash: '#/settings/models', ready: (p) => expect(p.getByRole('heading', { name: 'Local models' })).toBeVisible() },
  { name: 'settings, shortcuts', hash: '#/settings/shortcuts', ready: (p) => expect(p.locator('[data-shortcut]').first()).toBeVisible() },
  { name: 'settings, advanced', hash: '#/settings/advanced', ready: (p) => expect(p.getByRole('heading', { name: 'Advanced' })).toBeVisible() },
  { name: 'hardware', hash: '#/hardware', ready: (p) => expect(p.locator('[data-computer] .disclosure').first()).toBeVisible() },
  { name: 'profiles', hash: '#/profiles', ready: (p) => expect(p.getByTestId('sample-status')).toContainText('rendered') },
  { name: 'profiles, a copy with its keys', hash: '#/profiles/vlog', ready: (p) => expect(p.getByRole('button', { name: 'Duplicate taste' })).toBeVisible(),
    then: async (p) => { await p.getByRole('button', { name: 'Duplicate taste' }).click(); const keys = p.getByRole('switch', { name: /^Show keys/ }); if ((await keys.getAttribute('aria-checked')) !== 'true') await keys.click(); await p.getByRole('tab', { name: 'Questions' }).click(); await expect(p.locator('[data-question]').first()).toBeVisible(); } },
  { name: 'run', hash: `#/${T}/run`, ready: (p) => expect(p.getByRole('slider', { name: /^Scrub rendered/ })).toBeVisible() },
  { name: 'review', hash: `#/${T}/review`, ready: (p) => expect(p.locator('.viewer video, .viewer img').first()).toBeVisible(), primaries: 2 },
  { name: 'outputs', hash: `#/${T}/outputs`, ready: (p) => expect(p.getByRole('navigation', { name: 'Outputs' }).getByRole('button').first()).toBeVisible() },
  { name: 'command palette', hash: '#/hardware', ready: (p) => expect(p.locator('[data-computer] .disclosure').first()).toBeVisible(),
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

for (const scheme of ['dark', 'light'] as const) {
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
      if (got.primaries.length > (screen.primaries ?? 1)) found.primaries = got.primaries;
      if (Object.keys(found).length) wrong[screen.name] = found;
      await page.keyboard.press('Escape');
    }
    expect(wrong).toEqual({});
  });
}
