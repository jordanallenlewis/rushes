# Rushes web UI

The browser UI for `rushes serve` (ADR 0019): Svelte 5, Vite and TypeScript. It talks to the serve API only through
relative URLs, with the session token from the page URL, so the same build works on loopback and from another
machine on the LAN.

## Develop

Use Node 22 LTS. Install from the lockfile without install scripts:

```sh
cd ui
npm ci --ignore-scripts
npm run mock          # mock serve API on 127.0.0.1:8765 with the fixture take; prints the tokenised URL
npm run dev           # Vite on 5173, proxying /api and /media to RUSHES_API (default 127.0.0.1:8765)
```

Against a real server: `npm run build`, then `rushes serve --root <takes> --ui ui/dist --open`.

## Test

```sh
npm run check                 # svelte-check
npx vitest run                # unit and component tests (models, tokens/contrast, licence check, components)
npx playwright test           # browser tests against mock servers (one per state; older servers without capabilities too)
RUSHES_E2E_URL='<url serve printed>' RUSHES_E2E_TAKE=<take> RUSHES_E2E_PROFILE=<profile> npx playwright test
                              # the same browser checks against a real rushes serve
npx playwright test --project a11y
                              # accessibility: the scan and what it cannot see (below)
node ../scripts/licence_check_js.mjs --lock package-lock.json   # production licences must be permissive
```

Accessibility (`tests/e2e/a11y*.ts`): `a11y-states.ts` lists every page and the states they can be in. `a11y.spec.ts`
scans each one with axe, in dark and light, on a desk and on a phone, and fails on a fault of any impact with the
rule, the element and the reason; it measures the icons too. (A button that an open menu covers for the moment does
not count as too small.) `a11y-people.spec.ts` does what a scan cannot: it goes from a new project to the finished
video by keyboard alone, tabs through every state (a ring that stands out, a name, every control reached, in the order
the eye goes), and sets the text and the page to 200 %. A new page, dialog or menu gets a line in `a11y-states.ts`. In
components: `use:focusTrap` for a dialog, `use:closeOnLeave` for a popover, `use:roving` for tabs and choices; sizes
of text and controls are in rem (`var(--fs-…)`, `var(--h-…)`), widths in media queries in em, and a name that may be
cut uses `white-space: var(--one-line)`. The scan (`@axe-core/playwright`, MPL-2.0) is a tool of the tests only:
nothing of it is in the studio.

## Layout

- `src/lib/`: the typed API client (`api.ts`), the event reducers (`runModel.ts`, `agentModel.ts`), the review model
  (`reviewModel.ts`), design tokens (`tokens.ts`), the appearance settings (`theme.svelte.ts`), sources, keys and the
  autonomy dial.
- Design tokens: `src/lib/tokens.ts` computes both themes (OKLCH) and every scale; `vite-tokens.ts` turns them into
  the stylesheet `virtual:tokens.css`, the `theme-color` metas and `dist/tokens.json` (the window background per
  theme, for a native shell). `public/theme.js` puts the saved appearance on `<html>` before the first paint. The
  appearance and the autonomy level are kept by `src/lib/prefs.ts` in a cookie (shared by every port `rushes serve`
  and the desktop app start on) and in localStorage. Components use only token variables
  (`tests/unit/token-discipline.test.ts`); the desktop app's start page copies the palette, and
  `tests/unit/desktop-start-page.test.ts` keeps it the same.
- Native shell: the same build runs in a browser tab and in a desktop window. Everything that differs is in
  `src/lib/platform.ts`. The desktop app (`desktop/`, [docs/desktop.md](../docs/desktop.md)) is recognised by Tauri's
  own global and gives the page no hooks: it has a native title bar (so the page has no drag region), fixed native
  menus that open `#/new`, `#/` and `#/settings`, saves downloads to the Downloads folder and takes dropped files
  itself. A shell that does more announces itself by defining `window.__RUSHES_SHELL__` before the page's scripts
  run; every field is optional: `overlayTitleBar` (the toolbar and the sidebar's first row carry
  `data-tauri-drag-region`, and on macOS room is kept for the window buttons), `captionButtons` with `minimize`,
  `toggleMaximize` and `close` (the page draws 46 x 32 caption buttons), `material` (`vibrancy` or `mica`: the
  sidebar, and with Mica the toolbar, let the window show through), `onWindowState(tell)` (maximised, full screen),
  `setTheme(theme, background)` (the theme on screen and its window colour; `dist/tokens.json` has both colours for
  the time before the page loads), `setMenus(menus)` and `onCommand(run)` (the menu bar from the command registry;
  an item has `id`, `title`, `keys`, `accelerator` and `enabled`), `startDrag(path)` and `reveal(path)` (Outputs).
  `<html>` carries `data-os`, `data-chrome`, `data-inactive` and what the shell said, and the stylesheet does the
  rest (`tests/e2e/native-shell.spec.ts` stands in for a shell).
- `src/views/`: project list, new project, first run, take shell (run, review, outputs), profiles, hardware, settings. `src/components/`: everything they are built from.
- `mock/`: a mock of the serve API (`server.mjs`) and the fixture builder (`make-fixture.mjs`); fixtures are derived
  from the CC0 sample take (see `mock/fixtures/MANIFEST.md`).
