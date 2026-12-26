import { defineConfig } from '@playwright/test';
import type { MockOptions } from './tests/e2e/mock';

// Smoke tests against the mock server (ui/mock/server.mjs) serving the built UI. Every spec file gets a mock of its own,
// started with the flags its project has here (`mock`) on a free port and ended with the file (tests/e2e/mock.ts): what
// one file does never reaches another, so files run side by side. RUSHES_E2E_URL points the suite at a real `rushes
// serve` instead (tokenised URL); RUSHES_UI_DIST picks the build to serve (default dist).
const real = process.env.RUSHES_E2E_URL;
const STUDIO = ['--speed', '6', '--signoff', '--cam-corner'];

export default defineConfig<MockOptions>({
  testDir: 'tests/e2e',
  globalSetup: real ? undefined : './tests/e2e/clips.ts',
  workers: Number(process.env.RUSHES_E2E_WORKERS ?? 4),
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: [['list']],
  timeout: process.env.CI ? 120_000 : 45_000,
  expect: { timeout: process.env.CI ? 20_000 : 5_000 },  // CI runners can be CPU-starved by heavier work
  use: { colorScheme: 'dark', viewport: { width: 1600, height: 1000 }, trace: 'retain-on-failure' },
  projects: real
    ? [{ name: 'real', testMatch: /real\.spec\.ts/, use: { baseURL: real } }]
    : [
        { name: 'mock', testIgnore: /(soon|real|run-failed|run-hold|run-states|home\.empty|new-project\.no-capability|projects|setup|review|facelift|hardware-settings|profiles|styles|account|storyboard-player|storyboard|keep-style|usage-reports|first-look|calm|edit-history|five-pages|first-picture|notices|imports|states-true|states-every-page|saving|steady|after-apply|run-line|connection|loading|status-words|run-time|uploads)\.spec\.ts/, use: { mock: STUDIO } },
        // it reads the recorded run and its decisions from start to end: a run another file starts would change both.
        // Its colour check reads screenshot pixels: text is drawn in greyscale, since subpixel (LCD) text, which
        // fontconfig turns on for some machines (GitHub's Ubuntu runners), gives every glyph blue and red edges.
        { name: 'facelift', testMatch: /facelift\.spec\.ts/, use: { mock: STUDIO, launchOptions: { args: ['--disable-lcd-text'] } } },
        { name: 'soon', testMatch: /(?<!runs\.)soon\.spec\.ts/, use: { mock: ['--speed', '12', '--no-hub', '--no-feedback', '--no-draft', '--no-open', '--no-frame-history', '--no-sched', '--no-outputs', '--no-arrange'] } },
        { name: 'soon-runs', testMatch: /runs\.soon\.spec\.ts/, use: { mock: ['--speed', '12', '--no-feedback', '--no-draft', '--no-open', '--no-frame-history', '--no-sched', '--no-outputs', '--no-arrange'] } },
        { name: 'states', testMatch: /run-states\.spec\.ts/, use: { mock: STUDIO } },
        { name: 'failed', testMatch: /run-failed\.spec\.ts/, use: { mock: ['--speed', '30', '--signoff', '--cam-corner', '--scenario', 'failed'] } },
        { name: 'hold', testMatch: /run-hold\.spec\.ts/, use: { mock: ['--speed', '30', '--signoff', '--cam-corner', '--scenario', 'hold'] } },
        { name: 'empty-home', testMatch: /home\.empty\.spec\.ts/, use: { mock: ['--empty'] } },
        { name: 'no-new-take', testMatch: /new-project\.no-capability\.spec\.ts/, use: { mock: ['--no-new-take'] } },
        // deletes and renames change the listing: a mock of their own (its state is in memory; fixtures stay as they are)
        { name: 'projects', testMatch: /projects\.spec\.ts/, use: { mock: [] } },
        // Apply is refused while a run holds the take: a run another file starts on the shared mock would refuse it.
        // first-look and calm look at finished and empty pages, which such a run would change too.
        { name: 'review', testMatch: /(?<![\w.-])(review|first-look|first-picture|calm|five-pages)\.spec\.ts/, use: { mock: STUDIO } },
        // the first run changes the hardware and AI choice, which other files read
        { name: 'setup', testMatch: /setup\.spec\.ts/, use: { mock: ['--empty'] } },
        // the Hardware screen drops the worker and turns devices off, and the settings turn AI off
        { name: 'hardware', testMatch: /hardware-settings\.spec\.ts/, use: { mock: [] } },
        // the profile editor saves profiles, and every profile picker lists them
        { name: 'profiles', testMatch: /(?<![\w.-])profiles\.spec\.ts/, use: { mock: [] } },
        // it signs a run off and answers what to keep from it, which would put a question on every other file's pages
        { name: 'keep', testMatch: /keep-style\.spec\.ts/, use: { mock: ['--speed', '6', '--signoff', '--keep'] } },
        // usage reports as if somebody collected them: a step in the setup, and the notice after an update
        { name: 'reports', testMatch: /usage-reports\.spec\.ts/, use: { mock: ['--reports'] } },
        // shared styles: who is signed in, what is published, which profiles there are. Its sample clips are drawn first.
        { name: 'styles', testMatch: /(?<![\w.-])styles\.spec\.ts/, use: { mock: ['--speed', '12'] } },
        // the account: who is signed in, and the first start that offers it. A mock of its own.
        { name: 'account', testMatch: /(?<![\w.-])account\.spec\.ts/, use: { mock: ['--empty'] } },
        // it plays the storyboard: a run another file starts on the shared mock would put a second Pause on the page
        { name: 'storyboard', testMatch: /(?<![\w.-])storyboard\.spec\.ts/, use: { mock: STUDIO } },
        // it undoes and names versions, which every page of the take shows
        { name: 'edits', testMatch: /edit-history\.spec\.ts/, use: { mock: [...STUDIO, '--history'] } },
        // it changes the version, what is missing here and the space left
        { name: 'notices', testMatch: /notices\.spec\.ts/, use: { mock: ['--speed', '6', '--signoff'] } },
        // a server that fetches footage itself
        { name: 'imports', testMatch: /(?<![\w.-])imports\.spec\.ts/, use: { mock: ['--imports', 'google,dropbox,elsewhere', '--here'] } },
        // saving, applying and the line under the toolbar: each decides, applies and runs on a mock of its own
        { name: 'studio-line', testMatch: /(?<![\w.-])(saving|steady|after-apply|run-line|connection|loading|status-words)\.spec\.ts/, use: { mock: STUDIO } },
        // it follows one run from its start to its end, slowly enough (about 20 s) to be looked at many times
        { name: 'run-time', testMatch: /run-time\.spec\.ts/, use: { mock: ['--speed', '3', '--signoff'] } },
        // it makes the uploads of its server slow, and stops and starts one of its own
        { name: 'uploads', testMatch: /(?<![\w.-])uploads\.spec\.ts/, use: { mock: STUDIO } },
        // every state of every page, laid over the answers of a mock that no other file changes
        { name: 'all-states', testMatch: /states-(true|every-page)\.spec\.ts/, use: { mock: STUDIO } },
        // the player on its own page and server (made by the spec; needs ffmpeg): no mock, and its timings are measured
        { name: 'player', testMatch: /storyboard-player\.spec\.ts/ },
      ],
});
