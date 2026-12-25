import { defineConfig } from '@playwright/test';

// Smoke tests against the mock server (ui/mock/server.mjs) serving the built UI. A second mock without the
// feedback/draft/open capabilities checks the "coming soon" paths. RUSHES_E2E_URL points the suite at a real
// `rushes serve` instead (tokenised URL); RUSHES_UI_DIST picks the build to serve (default dist).
const dist = process.env.RUSHES_UI_DIST ?? 'dist';
const real = process.env.RUSHES_E2E_URL;
// Mocks on P through P+23 (RUSHES_E2E_PORT, default 18811): parallel worktrees pick their own. runs.soon.spec.ts gets
// a "soon" mock of its own: it reads the take's stopped run, which a run another file starts on the shared mock would
// hide behind "A run is going on this take" (a race between the two workers, not a timing problem).
const P = Number(process.env.RUSHES_E2E_PORT ?? 18811);

export default defineConfig({
  testDir: 'tests/e2e',
  workers: 2,
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: [['list']],
  timeout: process.env.CI ? 120_000 : 45_000,
  expect: { timeout: process.env.CI ? 20_000 : 5_000 },  // CI runners can be CPU-starved by heavier work
  use: { colorScheme: 'dark', viewport: { width: 1600, height: 1000 }, trace: 'retain-on-failure' },
  projects: real
    ? [{ name: 'real', testMatch: /real\.spec\.ts/, use: { baseURL: real } }]
    : [
        { name: 'mock', testIgnore: /(soon|real|run-failed|run-hold|run-states|home\.empty|new-project\.no-capability|projects|setup|review|facelift|hardware-settings|profiles|styles|account|storyboard-player|storyboard|keep-style|usage-reports|first-look|calm|edit-history|five-pages|first-picture|notices|mesh|imports)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P}/?t=e2e` } },
        // it reads the recorded run and its decisions from start to end: a run another file starts would change both.
        // Its colour check reads screenshot pixels: text is drawn in greyscale, since subpixel (LCD) text, which
        // fontconfig turns on for some machines (GitHub's Ubuntu runners), gives every glyph blue and red edges.
        { name: 'facelift', testMatch: /facelift\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 11}/?t=e2e`, launchOptions: { args: ['--disable-lcd-text'] } } },
        { name: 'soon', testMatch: /(?<!runs\.)soon\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 1}/?t=e2e` } },
        { name: 'soon-runs', testMatch: /runs\.soon\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 2}/?t=e2e` } },
        { name: 'states', testMatch: /run-states\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 5}/?t=e2e` } },
        { name: 'failed', testMatch: /run-failed\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 3}/?t=e2e` } },
        { name: 'hold', testMatch: /run-hold\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 4}/?t=e2e` } },
        { name: 'empty-home', testMatch: /home\.empty\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 6}/?t=e2e` } },
        { name: 'no-new-take', testMatch: /new-project\.no-capability\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 7}/?t=e2e` } },
        // deletes and renames change the listing: a mock of their own (its state is in memory; fixtures stay as they are)
        { name: 'projects', testMatch: /projects\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 8}/?t=e2e` } },
        // Apply is refused while a run holds the take: a run another file starts on the shared mock would refuse it.
        // first-look and calm look at finished and empty pages, which such a run would change too.
        { name: 'review', testMatch: /(?<![\w.-])(review|first-look|first-picture|calm|five-pages)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 10}/?t=e2e` } },
        // the first run changes the hardware and AI choice, which other files read
        { name: 'setup', testMatch: /setup\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 9}/?t=e2e` } },
        // the Hardware screen drops the worker and turns devices off, and the settings turn AI off
        { name: 'hardware', testMatch: /hardware-settings\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 12}/?t=e2e` } },
        // the profile editor saves profiles, and every profile picker lists them
        { name: 'profiles', testMatch: /(?<![\w.-])profiles\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 13}/?t=e2e` } },
        // it signs a run off and answers what to keep from it, which would put a question on every other file's pages
        { name: 'keep', testMatch: /keep-style\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 14}/?t=e2e` } },
        // usage reports as if somebody collected them: a step in the setup, and the notice after an update
        { name: 'reports', testMatch: /usage-reports\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 15}/?t=e2e` } },
        // shared styles: who is signed in, what is published, which profiles there are. Its sample clips are drawn first.
        { name: 'styles', testMatch: /(?<![\w.-])styles\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 16}/?t=e2e` } },
        // the account: who is signed in, and the first start that offers it. A mock of its own.
        { name: 'account', testMatch: /(?<![\w.-])account\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 20}/?t=e2e` } },
        // it plays the storyboard: a run another file starts on the shared mock would put a second Pause on the page
        { name: 'storyboard', testMatch: /(?<![\w.-])storyboard\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 17}/?t=e2e` } },
        // it undoes and names versions, which every page of the take shows
        { name: 'edits', testMatch: /edit-history\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 18}/?t=e2e` } },
        // it changes the version, what is missing here and the space left
        { name: 'notices', testMatch: /notices\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 19}/?t=e2e` } },
        // two devices of a mesh: the first lists and opens the projects of the second (P + 23)
        { name: 'mesh', testMatch: /(?<![\w.-])mesh\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 22}/?t=e2e` } },
        // a server that fetches footage itself
        { name: 'imports', testMatch: /(?<![\w.-])imports\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${P + 21}/?t=e2e` } },
        // the player on its own page and server (made by the spec; needs ffmpeg): no mock, and its timings are measured
        { name: 'player', testMatch: /storyboard-player\.spec\.ts/ },
      ],
  webServer: real
    ? undefined
    : [
        { command: `node mock/server.mjs --port ${P} --token e2e --speed 6 --signoff --cam-corner --ui ${dist}`, url: `http://127.0.0.1:${P}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 10} --token e2e --speed 6 --signoff --cam-corner --ui ${dist}`, url: `http://127.0.0.1:${P + 10}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 17} --token e2e --speed 6 --signoff --cam-corner --ui ${dist}`, url: `http://127.0.0.1:${P + 17}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 11} --token e2e --speed 6 --signoff --cam-corner --ui ${dist}`, url: `http://127.0.0.1:${P + 11}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 1} --token e2e --speed 12 --no-hub --no-feedback --no-draft --no-open --no-frame-history --no-sched --no-outputs --no-arrange --ui ${dist}`, url: `http://127.0.0.1:${P + 1}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 2} --token e2e --speed 12 --no-feedback --no-draft --no-open --no-frame-history --no-sched --no-outputs --no-arrange --ui ${dist}`, url: `http://127.0.0.1:${P + 2}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 3} --token e2e --speed 30 --signoff --cam-corner --scenario failed --ui ${dist}`, url: `http://127.0.0.1:${P + 3}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 4} --token e2e --speed 30 --signoff --cam-corner --scenario hold --ui ${dist}`, url: `http://127.0.0.1:${P + 4}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 5} --token e2e --speed 6 --signoff --cam-corner --ui ${dist}`, url: `http://127.0.0.1:${P + 5}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 6} --token e2e --empty --ui ${dist}`, url: `http://127.0.0.1:${P + 6}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 7} --token e2e --no-new-take --ui ${dist}`, url: `http://127.0.0.1:${P + 7}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 8} --token e2e --ui ${dist}`, url: `http://127.0.0.1:${P + 8}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 9} --token e2e --empty --ui ${dist}`, url: `http://127.0.0.1:${P + 9}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 12} --token e2e --ui ${dist}`, url: `http://127.0.0.1:${P + 12}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 13} --token e2e --ui ${dist}`, url: `http://127.0.0.1:${P + 13}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 14} --token e2e --speed 6 --signoff --keep --ui ${dist}`, url: `http://127.0.0.1:${P + 14}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 15} --token e2e --reports --ui ${dist}`, url: `http://127.0.0.1:${P + 15}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 18} --token e2e --speed 6 --signoff --cam-corner --history --ui ${dist}`, url: `http://127.0.0.1:${P + 18}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 20} --token e2e --empty --ui ${dist}`, url: `http://127.0.0.1:${P + 20}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 21} --token e2e --imports google,dropbox,elsewhere --here --ui ${dist}`, url: `http://127.0.0.1:${P + 21}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 19} --token e2e --speed 6 --signoff --ui ${dist}`, url: `http://127.0.0.1:${P + 19}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 22} --mesh ${P + 23} --token e2e --speed 6 --signoff --cam-corner --ui ${dist}`, url: `http://127.0.0.1:${P + 22}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/server.mjs --port ${P + 23} --token e2e --speed 6 --signoff --cam-corner --ui ${dist}`, url: `http://127.0.0.1:${P + 23}/`, reuseExistingServer: false, stdout: 'ignore' },
        { command: `node mock/hub-clips.mjs --quick && node mock/server.mjs --port ${P + 16} --token e2e --speed 12 --ui ${dist}`, url: `http://127.0.0.1:${P + 16}/`, reuseExistingServer: false, stdout: 'ignore' },
      ],
});
