// Every page of the studio and every state of it that looks different: what the accessibility tests go through
// (a11y.spec.ts scans each one; a11y-people.spec.ts walks them by keyboard, with large text and with less motion).
// A new page or dialog gets a line here.
import { readFileSync } from 'node:fs';
import { expect, type Page } from '@playwright/test';
import { openMode } from './util';

export interface State {
  name: string;
  hash: string;
  /** What kind of mock server it needs; none: a finished run, a new project and the usual abilities. */
  flags?: string[];
  /** Before the page loads: what the server answers instead. */
  before?: (page: Page) => Promise<unknown>;
  /** From the page to the state. */
  go?: (page: Page) => Promise<unknown>;
  /** What is there once the state is. */
  shows: (page: Page) => ReturnType<Page['locator']>;
  /** Only for one kind of screen. */
  only?: 'desk' | 'phone';
}

const RUN = '#/take/sample-take/talking-head';
/** The inspector is open: a window with little room (or large text) waits for somebody to ask for it. */
const inspect = async (page: Page) => { const show = page.getByRole('button', { name: 'Show the inspector' }); await page.locator('.toolbar .insp-toggle').waitFor(); if (await show.isVisible()) await show.click(); };
const auth = { Authorization: 'Bearer e2e' };
const button = (page: Page, name: string | RegExp, exact = true) => page.getByRole('button', { name, exact }).first();
const more = (page: Page) => button(page, 'More: cancel run, output folder, shortcuts').click();
const hub = (page: Page, data: Record<string, unknown>) => page.request.post('/__mock/hub', { data, headers: auth });
const mock = (page: Page, what: string, data: unknown) => page.request.post(`/mock/${what}`, { data, headers: auth });
const envelope = (data: unknown, ok = true) => ({ rushes_json: 1, command: 'x', ok, data, error: null, warnings: [] });

async function runAgain(page: Page) {
  await more(page);
  await page.getByRole('menuitem', { name: /Run again|Run from the start/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Run again' }).click();
}

/** A server that can do more or less than the mock does by itself. */
const can = (what: Record<string, boolean>) => (page: Page) => page.route('**/api/contract', async (r) => {
  const got = await (await r.fetch()).json();
  Object.assign(got.data.serve.capabilities, what);
  await r.fulfill({ json: got });
});
/** The storyboard's own answers: the mock server has none. Its pictures and sound come from the fixture take. */
const boards = JSON.parse(readFileSync(new URL('../../../tests/data/storyboard-edits.json', import.meta.url), 'utf8'));
const talked = JSON.parse(readFileSync(new URL('../../../tests/data/storyboard-strategy.json', import.meta.url), 'utf8'));
const board = (o: { talk?: boolean; none?: boolean; making?: boolean; failed?: boolean; approves?: boolean } = {}) => async (page: Page) => {
  await page.route('**/api/contract', async (r) => {
    const got = await (await r.fetch()).json();
    got.data.serve.capabilities.storyboard = true;
    got.data.serve.capabilities.storyboard_approval = !!o.approves;
    await r.fulfill({ json: got });
  });
  const film = { kind: 'video', duration: 25, width: 640, height: 360, fps: 30, voice: true, light: [true] };
  const making = o.making ? { state: 'running', step: 'reading', started: 1, files: [{ name: 'harbour.mov', kind: 'video', duration: 25, words: null, pictures: false }], improved: 0, problems: [], error: null } : o.failed ? { state: 'failed', step: 'reading', started: 1, files: [], improved: 0, problems: [], error: 'No recording here opens.' } : null;
  const ops: object[] = [];
  await page.route('**/api/takes/sample-take/storyboard?**', (r) => r.fulfill({ json: envelope(o.none || o.making || o.failed ? { state: 'none', stamp: '', making } : {
    state: 'ready', stamp: 'one', making: null, rev: 'aaaaaaaa', newest: 'aaaaaaaa', board: o.talk ? talked.board : boards.board, words: boards.words, captions: boards.captions,
    files: { 'harbour.mov': { key: 'h', ...film }, 'low-water.mp4': { key: 'l', ...film } }, log: { start: {}, operations: ops },
    ...(o.talk ? { strategy: { ...talked.cases[0].strategy, offer: null } } : {}),
    ...(o.approves ? { approval: { state: 'none', seen: '00000000', at: null, by: null, changes: [] } } : {}),
  }) }));
  const picture = readFileSync(new URL('../../mock/fixtures/root/sample-take/_rushes/talking-head/mock/live/render/0.jpg', import.meta.url));
  await page.route('**/api/takes/sample-take/storyboard/edits?**', (r) => {
    const body = r.request().postDataJSON() as { operations: object[]; seen: number };
    ops.push(...body.operations.map((x) => ({ schema: 'rushes.edit_log/1', by: 'person', at: '2026-01-01T10:00:00Z', ...x })));
    return r.fulfill({ json: envelope({ operations: ops.slice(body.seen), total: ops.length }) });
  });
  await page.route('**/media/sample-take/@light/**', (r) => (/\.jpg/.test(r.request().url()) ? r.fulfill({ body: picture, contentType: 'image/jpeg' }) : r.fulfill({ status: 404 })));
};
const PART = '.cell button, button.line';
const removed = async (page: Page) => { await page.locator(PART).nth(1).click(); await button(page, 'Remove').click(); };

const newProject = async (page: Page) => {
  await page.getByLabel('Project name').fill('a11y-project');
  await page.getByRole('button', { name: 'Create folder' }).click();
  await expect(page.getByRole('heading', { name: 'Add footage' })).toBeVisible();
};
const styles = ['--speed', '12'];
const signedIn = (page: Page) => hub(page, { reset: true, handle: 'morning-light' });

export const STATES: State[] = [
  // projects
  { name: 'projects, as cards', hash: '#/', shows: (p) => p.locator('article[data-take]') },
  { name: 'projects, as a list', hash: '#/', go: (p) => button(p, 'List').click(), shows: (p) => p.locator('[data-layout="list"] article') },
  { name: 'projects, none in this state', hash: '#/', go: (p) => p.locator('[data-filter]').last().click(), shows: (p) => p.locator('main') },
  { name: 'projects, one menu open', hash: '#/', go: (p) => button(p, /^More for/).click(), shows: (p) => p.getByRole('menu') },
  { name: 'projects, rename', hash: '#/', go: async (p) => { await button(p, /^More for/).click(); await p.getByRole('menuitem', { name: 'Rename' }).click(); }, shows: (p) => p.getByRole('dialog', { name: 'Rename project' }) },
  { name: 'projects, delete', hash: '#/', go: async (p) => { await button(p, /^More for/).click(); await p.getByRole('menuitem', { name: /^Delete/ }).click(); }, shows: (p) => p.getByRole('alertdialog') },
  { name: 'projects, selecting, then deleted', hash: '#/', go: async (p) => {
    await button(p, 'List options').click(); await p.getByRole('menuitem', { name: 'Select' }).click(); await p.keyboard.press('Control+a');
    await p.getByRole('region', { name: 'Selected projects' }).getByRole('button', { name: /Delete/ }).click();
    await p.getByRole('alertdialog').getByRole('button', { name: /^Delete/ }).click(); await p.locator('details.trash summary').click();
  }, shows: (p) => p.locator('details.trash[open] li') },
  { name: 'projects, choosing which to delete', hash: '#/', go: async (p) => { await button(p, 'List options').click(); await p.getByRole('menuitem', { name: 'Select' }).click(); }, shows: (p) => p.getByRole('region', { name: 'Selected projects' }) },
  { name: 'projects, none yet', hash: '#/', flags: ['--empty'], go: async (p) => { await button(p, 'Skip setup').click(); }, shows: (p) => p.getByRole('heading', { name: 'Drop footage to start a project' }) },
  { name: 'projects, the server is away', hash: '#/', before: (p) => p.route('**/api/takes', (r) => r.fulfill({ status: 500, json: envelope(null, false) })), shows: (p) => button(p, 'Try again') },
  // the first start
  { name: 'setup, hardware', hash: '#/setup', flags: ['--empty'], shows: (p) => p.getByRole('dialog', { name: 'Set up Rushes' }).locator('.device') },
  { name: 'setup, hardware with everything open', hash: '#/setup', flags: ['--empty'], go: async (p) => { await p.getByText('Use another computer too').click(); await p.getByText('Tools on this computer').click(); await p.getByText('More options').click(); }, shows: (p) => button(p, 'Add device') },
  { name: 'setup, AI services', hash: '#/setup', flags: ['--empty'], go: (p) => button(p, 'Continue').click(), shows: (p) => p.getByRole('heading', { name: 'Choose an AI service, or none' }) },
  { name: 'setup, footage', hash: '#/setup', flags: ['--empty'], go: async (p) => { await button(p, 'Continue').click(); await expect(p.getByRole('heading', { name: 'Choose an AI service, or none' })).toBeVisible(); await button(p, 'Continue').click(); }, shows: (p) => p.getByRole('heading', { name: 'Add your footage' }) },
  { name: 'setup, the check', hash: '#/setup', flags: ['--empty'], go: async (p) => { await button(p, 'Continue').click(); await button(p, 'Test these choices').click(); await button(p, 'Run the test').click(); }, shows: (p) => p.locator('[data-check]') },
  { name: 'setup, usage reports', hash: '#/setup/reports', flags: ['--reports'], shows: (p) => p.getByRole('dialog') },
  // a new project
  { name: 'new project, a name', hash: '#/new', shows: (p) => p.getByLabel('Project name') },
  { name: 'new project, a name that cannot be', hash: '#/new', go: async (p) => { await p.getByLabel('Project name').fill('../x'); await button(p, 'Create folder').click(); }, shows: (p) => p.getByText('Start with a letter or a digit.') },
  { name: 'new project, footage', hash: '#/new', go: async (p) => { await newProject(p); await p.locator('input[type=file]').setInputFiles({ name: 'camera.mp4', mimeType: 'video/mp4', buffer: Buffer.alloc(2048) }); }, shows: (p) => p.getByTestId('take-files') },
  { name: 'new project, footage from elsewhere', hash: '#/new', flags: ['--imports', 'google,dropbox,elsewhere', '--here'], go: newProject, shows: (p) => p.getByRole('group', { name: 'Footage kept online' }) },
  { name: 'new project, choices', hash: '#/new/sample-take', shows: (p) => p.getByRole('radio') },
  { name: 'new project, every choice', hash: '#/new/sample-take', go: async (p) => { await p.locator('details.advanced > summary').click(); await p.locator('details.mode > summary').click(); }, shows: (p) => p.getByRole('radiogroup') },
  { name: 'new project, start', hash: '#/new/sample-take', go: (p) => button(p, 'Continue').click(), shows: (p) => p.getByRole('heading', { name: 'Ready to start' }) },
  { name: 'new project, not on this server', hash: '#/new', flags: ['--no-new-take'], shows: (p) => p.locator('main') },
  // the storyboard
  { name: 'storyboard', hash: `${RUN}/storyboard`, before: board(), shows: (p) => p.locator(PART) },
  { name: 'storyboard, one part', hash: `${RUN}/storyboard`, before: board(), go: (p) => p.locator(PART).nth(1).click(), shows: (p) => button(p, 'Remove') },
  { name: 'storyboard, its history', hash: `${RUN}/storyboard`, before: board(), go: async (p) => { await removed(p); await p.getByRole('tab', { name: 'History' }).first().click(); }, shows: (p) => button(p, /^Undo: Removed/) },
  { name: 'storyboard, its questions', hash: `${RUN}/storyboard`, before: board({ talk: true, approves: true }), shows: (p) => p.locator(PART) },
  { name: 'storyboard, none yet', hash: `${RUN}/storyboard`, before: board({ none: true }), shows: (p) => button(p, 'Make storyboard') },
  { name: 'storyboard, being made', hash: `${RUN}/storyboard`, before: board({ making: true }), shows: (p) => p.getByText('harbour.mov') },
  { name: 'storyboard, it could not be made', hash: `${RUN}/storyboard`, before: board({ failed: true }), shows: (p) => p.getByText('No recording here opens.') },
  { name: 'storyboard, a part left out', hash: `${RUN}/storyboard`, before: board({ approves: true }), go: async (p) => { await removed(p); await p.getByRole('tab', { name: /^Left out/ }).first().click(); }, shows: (p) => button(p, /^Bring back/) },
  // the run
  { name: 'run, finished', hash: `${RUN}/run`, shows: (p) => p.locator('.status-strip h1') },
  { name: 'run, with its details', hash: `${RUN}/run`, go: async (p) => { await p.locator('.phases button').first().click(); }, shows: (p) => p.locator('.phases [aria-expanded="true"]') },
  { name: 'run, where steps run', hash: `${RUN}/run`, go: async (p) => { await p.locator('.phases button').first().click(); await button(p, /where steps run/i).click(); }, shows: (p) => p.getByRole('dialog', { name: 'Where steps run' }) },
  { name: 'run, two versions side by side', hash: `${RUN}/run`, go: async (p) => {
    await p.locator('.phases button').first().click(); await p.getByText('Outputs and versions').click(); await button(p, /^Versions/).click();
    for (const n of [1, 2]) await p.getByLabel(`Pick version ${n} to compare`).check();
    await button(p, 'Compare the two picked').click();
  }, shows: (p) => p.getByRole('region', { name: 'Version 1 beside version 2' }) },
  { name: 'run, the menu', hash: `${RUN}/run`, go: openMode, shows: (p) => p.getByRole('radiogroup') },
  { name: 'run, the other runs', hash: `${RUN}/run`, go: (p) => button(p, /^Run: /).click(), shows: (p) => p.getByRole('listbox'), only: 'desk' },
  { name: 'run, a question first', hash: `${RUN}/run`, go: async (p) => { await more(p); await p.getByRole('menuitem', { name: /Run again|Run from the start/ }).click(); }, shows: (p) => p.getByRole('alertdialog') },
  { name: 'run, going', hash: `${RUN}/run`, flags: ['--speed', '0.5', '--signoff', '--cam-corner'], go: runAgain, shows: (p) => p.locator('.status-strip').getByRole('button', { name: 'Pause' }) },
  { name: 'run, paused', hash: `${RUN}/run`, flags: ['--speed', '0.5', '--signoff', '--cam-corner'], go: async (p) => { await runAgain(p); await p.locator('.status-strip').getByRole('button', { name: 'Pause' }).click(); }, shows: (p) => p.locator('.status-strip').getByRole('button', { name: 'Resume' }) },
  { name: 'run, cancelled', hash: `${RUN}/run`, flags: ['--speed', '0.5', '--signoff', '--cam-corner'], go: async (p) => { await runAgain(p); await p.locator('.status-strip').getByRole('button', { name: 'Pause' }).waitFor(); await more(p); await p.getByRole('menuitem', { name: 'Cancel run' }).click(); await p.getByRole('alertdialog').getByRole('button', { name: 'Cancel run' }).click(); }, shows: (p) => p.locator('.status-strip h1', { hasText: /cancel|stopped/i }) },
  { name: 'run, waiting for a sign-off', hash: `${RUN}/run`, flags: ['--speed', '200', '--signoff', '--cam-corner', '--scenario', 'hold'], go: runAgain, shows: (p) => button(p, 'Sign off the look') },
  { name: 'run, failed', hash: `${RUN}/run`, flags: ['--speed', '200', '--signoff', '--cam-corner', '--scenario', 'failed'], go: async (p) => { await runAgain(p); await p.locator('.status-strip').getByRole('button', { name: 'Details' }).click(); await p.getByText('Technical details').click(); }, shows: (p) => p.locator('.technical[open]') },
  { name: 'run, never started', hash: '#/take/obs-take/talking-head/run', shows: (p) => p.getByRole('heading', { name: 'This project has not run yet' }) },
  { name: 'run, not there', hash: '#/take/nothing-here/talking-head/run', shows: (p) => button(p, 'Back to projects') },
  { name: 'run, what to keep', hash: `${RUN}/outputs`, flags: ['--speed', '6', '--signoff', '--keep'], before: async (p) => { for (const g of ['cut', 'look', 'package']) await p.request.post(`api/takes/sample-take/signoff/${g}`, { headers: auth, data: { profile: 'talking-head' } }); }, shows: (p) => p.getByRole('heading', { name: 'Keep any of this for your next video?' }) },
  { name: 'run, how often to ask', hash: `${RUN}/run`, go: async (p) => { await inspect(p); await button(p, /^How often to ask/).click(); }, shows: (p) => p.getByRole('radio', { name: /Guided/ }), only: 'desk' },
  { name: 'run, a server that can do less', hash: `${RUN}/run`, before: can({ feedback: false, draft: false, open_folder: false, stage_devices: false, frame_history: false, outputs: false }), shows: (p) => p.locator('.status-strip h1') },
  // the agent
  { name: 'agent, on a phone', hash: `${RUN}/run`, go: (p) => button(p, /^Agent/).click(), shows: (p) => p.getByRole('dialog', { name: 'Agent' }), only: 'phone' },
  // the review
  { name: 'review', hash: `${RUN}/review`, shows: (p) => p.locator('li.dec') },
  { name: 'review, with a change', hash: `${RUN}/review`, go: async (p) => { await p.locator('li.dec').first().waitFor(); await p.keyboard.press('ArrowDown'); await p.keyboard.press('r'); }, shows: (p) => button(p, /^Apply 1 change/), only: 'desk' },
  { name: 'review, before and after', hash: `${RUN}/review`, go: async (p) => { await p.locator('li.dec').first().waitFor(); await p.keyboard.press('b'); }, shows: (p) => p.getByRole('slider', { name: 'Before / after wipe' }), only: 'desk' },
  { name: 'review, arranging and editing cuts', hash: `${RUN}/review`, go: async (p) => { await button(p, 'Arrange').click(); await button(p, 'Edit cuts').click(); }, shows: (p) => p.locator('.band'), only: 'desk' },
  { name: 'review, a mark on the picture', hash: `${RUN}/review`, go: async (p) => { await p.locator('li.dec').first().waitFor(); await p.keyboard.press('Control+k'); await p.getByRole('combobox', { name: /command/i }).fill('Mark the frame'); await p.keyboard.press('Enter'); }, shows: (p) => p.getByRole('radiogroup', { name: 'Shape to draw' }), only: 'desk' },
  { name: 'review, a note with its mark', hash: `${RUN}/review`, go: async (p) => {
    await p.locator('li.dec').first().waitFor(); await p.keyboard.press('Control+k'); await p.getByRole('combobox', { name: /command/i }).fill('Mark the frame'); await p.keyboard.press('Enter');
    await p.getByTestId('marks').focus(); await p.keyboard.press('Enter'); await p.getByLabel('Note at the playhead').fill('Hold this longer'); await p.keyboard.press('Enter');
  }, shows: (p) => p.getByText('Hold this longer'), only: 'desk' },
  { name: 'review, an offer for the style', hash: `${RUN}/review`, before: async (p) => {
    await can({ style: true })(p);
    const row = { key: 'captions.position', current: 0.915, proposed: 0.82, why: 'you moved the captions up', rule: 'profile', confidence: 0.75, evidence: { takes: ['monday', 'tuesday', 'friday'], decisions: [], of: 4 } };
    await p.route('**/api/profiles/*/learn*', (r) => r.fulfill({ json: envelope({ rows: [row], blocked_by_lock: [], rejected: [], takes: ['monday'], own: true, written: [] }) }));
  }, go: async (p) => { await p.locator('li.dec').first().waitFor(); await p.keyboard.press('ArrowDown'); await p.keyboard.press('r'); await button(p, /^Apply 1 change/).click(); }, shows: (p) => p.getByTestId('style-offer'), only: 'desk' },
  { name: 'review, picture tools', hash: `${RUN}/review`, go: (p) => button(p, 'Picture tools').click(), shows: (p) => p.locator('#picture-tools'), only: 'phone' },
  { name: 'review, sign-off', hash: `${RUN}/review`, go: (p) => button(p, /^Sign(ed|-off| off)/).click(), shows: (p) => p.getByRole('dialog', { name: 'Sign-off' }) },
  { name: 'review, the history', hash: `${RUN}/review`, flags: ['--speed', '6', '--signoff', '--cam-corner', '--history'], go: async (p) => { await inspect(p); await p.getByRole('tab', { name: 'History' }).click(); }, shows: (p) => p.getByRole('region', { name: 'History', exact: true }), only: 'desk' },
  { name: 'review, the history on a phone', hash: `${RUN}/review`, flags: ['--speed', '6', '--signoff', '--cam-corner', '--history'], go: async (p) => { await more(p); await p.getByRole('menuitem', { name: 'History of the edit' }).click(); }, shows: (p) => p.getByRole('dialog', { name: 'History of the edit' }), only: 'phone' },
  { name: 'review, layers on the timeline', hash: `${RUN}/review`, before: can({ live_edit: true }), shows: (p) => p.locator('[data-mark^="graphic:"]'), only: 'desk' },
  { name: 'review, nothing yet', hash: '#/take/obs-take/talking-head/review', shows: (p) => p.getByText('Nothing to review yet') },
  { name: 'review, why a part was left out', hash: `${RUN}/review`, go: async (p) => { await button(p, 'Source time').click(); await p.getByRole('group', { name: 'The whole take' }).getByRole('button', { name: /^Left out: / }).nth(2).click(); }, shows: (p) => p.getByRole('dialog', { name: 'Left out of the video' }), only: 'desk' },
  { name: 'review, a server that can do less', hash: `${RUN}/review`, before: can({ feedback: false, draft: false, signoff: false }), shows: (p) => p.locator('li.dec') },
  // the outputs
  { name: 'outputs, the video', hash: `${RUN}/outputs`, shows: (p) => p.locator('.outputs video') },
  { name: 'outputs, export', hash: `${RUN}/outputs`, go: (p) => button(p, 'Export…').click(), shows: (p) => p.getByRole('menu', { name: 'Quick export' }) },
  { name: 'outputs, the thumbnails', hash: `${RUN}/outputs`, go: (p) => p.locator('[data-output]', { hasText: /thumbnail/i }).first().click(), shows: (p) => p.locator('.grid3 img') },
  { name: 'outputs, a picture at full size', hash: `${RUN}/outputs`, go: async (p) => { await p.locator('[data-output]', { hasText: /thumbnail/i }).first().click(); await p.locator('.grid3 button').first().dblclick(); }, shows: (p) => p.locator('.peek img') },
  { name: 'outputs, the captions', hash: `${RUN}/outputs`, go: (p) => p.locator('[data-output]', { hasText: /captions/i }).first().click(), shows: (p) => p.locator('.stage.text') },
  { name: 'outputs, title and description', hash: `${RUN}/outputs`, go: (p) => p.locator('[data-output]', { hasText: /title/i }).first().click(), shows: (p) => p.locator('.stage.text') },
  { name: 'outputs, the checks', hash: `${RUN}/outputs`, go: async (p) => { for (const c of await p.locator('details.checks > summary').all()) await c.click(); }, shows: (p) => p.locator('details.checks') },
  { name: 'outputs, nothing yet', hash: '#/take/obs-take/talking-head/outputs', shows: (p) => p.getByText('Nothing made yet') },
  // hardware
  { name: 'hardware', hash: '#/hardware', shows: (p) => p.locator('[data-device]') },
  { name: 'hardware, another device', hash: '#/hardware', go: async (p) => { await p.locator('[data-device="worker"] .pick').click(); }, shows: (p) => button(p, 'Test connection') },
  { name: 'hardware, others may use it', hash: '#/hardware', go: (p) => p.getByTestId('sharing').getByRole('switch', { name: 'Others may use this device' }).click(), shows: (p) => button(p, 'Show a code') },
  { name: 'hardware, the firewall is in the way', hash: '#/hardware', before: (p) => mock(p, 'firewall', { wall: 'ufw' }), go: (p) => p.getByTestId('sharing').getByRole('switch', { name: 'Others may use this device' }).click(), shows: (p) => p.getByTestId('sharing-firewall') },
  { name: 'hardware, add a device', hash: '#/hardware', go: (p) => button(p, 'Add device').click(), shows: (p) => p.getByRole('dialog', { name: 'Add device' }) },
  { name: 'hardware, a server without setup', hash: '#/hardware', before: can({ setup: false, sharing: false, hardware_live: false }), shows: (p) => p.getByText('This Rushes server does not list its hardware') },
  { name: 'hardware, a model is missing', hash: '#/hardware', before: (p) => mock(p, 'readiness', { missing: [{ task: 'align/words', parts: [{ id: 'wav2vec2-base-960h-onnx', name: 'Word timing', licence: 'Apache-2.0', size: 378e6, download: true }] }] }), shows: (p) => p.locator('main, .notice').getByText('Word timing') },
  // profiles and shared styles
  { name: 'profiles', hash: '#/profiles', shows: (p) => p.getByTestId('profile-cli') },
  { name: 'profiles, they cannot be loaded', hash: '#/profiles', before: (p) => p.route('**/api/profiles', (r) => r.fulfill({ status: 500, json: envelope(null, false) })), shows: (p) => p.locator('main').getByRole('button', { name: 'Try again' }) },
  { name: 'profiles, a copy being changed', hash: '#/profiles/vlog', go: async (p) => { await button(p, 'Duplicate to edit').click(); const keys = p.getByRole('switch', { name: /^Show keys/ }).first(); if (await keys.isVisible() && (await keys.getAttribute('aria-checked')) !== 'true') await keys.click(); }, shows: (p) => button(p, 'Save as…') },
  { name: 'profiles, the file', hash: '#/profiles/vlog', go: async (p) => { await button(p, 'Duplicate to edit').click(); await p.getByRole('tab', { name: 'File' }).click(); }, shows: (p) => p.getByRole('tab', { name: 'File', selected: true }) },
  { name: 'profiles, save as', hash: '#/profiles/vlog', go: async (p) => { await button(p, 'Duplicate to edit').click(); await button(p, 'Save as…').click(); }, shows: (p) => p.getByRole('dialog') },
  { name: 'profiles, from questions', hash: '#/profiles', go: (p) => button(p, 'Build from questions').click(), shows: (p) => p.getByLabel('Profile name', { exact: true }) },
  { name: 'styles', hash: '#/styles', flags: styles, shows: (p) => p.getByTestId('style-list').locator('[data-style]') },
  { name: 'styles, one style', hash: '#/styles/paper-boat/quick-cuts', flags: styles, shows: (p) => button(p, 'Get this style') },
  { name: 'styles, one style, signed in', hash: '#/styles/paper-boat/quick-cuts', flags: styles, before: signedIn, go: async (p) => { await button(p, 'Write a comment').click(); await p.getByText('Rate single parts').first().click({ timeout: 2000 }).catch(() => undefined); }, shows: (p) => button(p, 'Comment') },
  { name: 'styles, get one', hash: '#/styles/paper-boat/quick-cuts', flags: styles, go: (p) => button(p, 'Get this style').click(), shows: (p) => p.getByRole('dialog') },
  { name: 'styles, try one', hash: '#/styles/paper-boat/quick-cuts', flags: styles, go: async (p) => { await button(p, 'Try it on my video').click(); await p.getByLabel('Which project?').selectOption('sample-take'); await button(p, 'Make a draft').click(); }, shows: (p) => p.getByTestId('try-video') },
  { name: 'styles, one that is not there', hash: '#/styles/paper-boat/not-there', flags: styles, shows: (p) => p.locator('main').getByRole('heading') },
  { name: 'styles, report one', hash: '#/styles/paper-boat/quick-cuts', flags: styles, before: signedIn, go: (p) => button(p, /^Report the/).click(), shows: (p) => p.getByRole('dialog') },
  { name: 'styles, share one', hash: '#/profiles/my-show/share', flags: styles, before: signedIn, shows: (p) => p.locator('main') },
  { name: 'styles, share one, signed out', hash: '#/profiles/my-show/share', flags: styles, before: (p) => hub(p, { reset: true }), shows: (p) => p.locator('main') },
  { name: 'styles, of a person', hash: '#/styles/@paper-boat', flags: styles, shows: (p) => p.getByRole('heading', { level: 1 }) },
  // the settings
  ...['general', 'account', 'appearance', 'ai', 'models', 'updates', 'notices', 'shortcuts', 'advanced'].map((id): State => ({ name: `settings, ${id}`, hash: `#/settings/${id}`, shows: (p) => p.locator(`.form[data-section="${id}"] h2`) })),
  { name: 'settings, AI services with everything open', hash: '#/settings/ai', go: async (p) => { for (const d of await p.locator('main details:not([open]) > summary').all()) if (await d.isVisible()) await d.click(); await p.getByRole('switch', { name: 'Use OpenAI API' }).click(); }, shows: (p) => p.getByLabel('Model name') },
  { name: 'settings, the test of the models', hash: '#/settings/models', go: (p) => button(p, 'Run the test').click(), shows: (p) => p.locator('[data-check]') },
  { name: 'settings, signing in', hash: '#/settings/account', flags: ['--empty'], before: (p) => hub(p, { reset: true }).then(() => undefined), go: (p) => p.locator('main').getByRole('button', { name: 'Sign in' }).click(), shows: (p) => p.getByTestId('signin-code') },
  // over every page
  { name: 'the command palette', hash: '#/', go: (p) => p.keyboard.press('Control+k'), shows: (p) => p.getByRole('dialog', { name: 'Command palette' }).getByRole('option') },
  { name: 'the command palette, help', hash: '#/', go: async (p) => { await p.keyboard.press('Control+k'); await p.keyboard.type('?'); }, shows: (p) => p.getByRole('dialog', { name: 'Command palette' }).getByRole('option') },
  { name: 'the command palette, nothing found', hash: '#/', go: async (p) => { await p.keyboard.press('Control+k'); await p.keyboard.type('qqqqzz'); }, shows: (p) => p.getByRole('dialog', { name: 'Command palette' }) },
  { name: 'the keyboard shortcuts', hash: `${RUN}/review`, go: async (p) => { await p.locator('li.dec').first().waitFor(); await p.keyboard.press('?'); }, shows: (p) => p.getByRole('dialog', { name: 'Keyboard shortcuts' }) },
  { name: 'the background tasks', hash: '#/', go: (p) => p.keyboard.press('Control+9'), shows: (p) => p.getByRole('dialog', { name: 'Background tasks' }), only: 'desk' },
  { name: 'the notices', hash: '#/', go: async (p) => { await button(p, /^More for/).click(); await p.getByRole('menuitem', { name: 'Remove from list' }).click(); await p.locator('.notice').first().waitFor(); await button(p, /^Notices/).click(); }, shows: (p) => p.getByRole('dialog', { name: 'Notices' }) },
  { name: 'a notice', hash: '#/', go: async (p) => { await button(p, /^More for/).click(); await p.getByRole('menuitem', { name: 'Remove from list' }).click(); }, shows: (p) => p.locator('.notice') },
  { name: 'a new version', hash: '#/settings/updates', before: (p) => mock(p, 'updates', { version: '0.4.0b2', auto: true, checked: null, newest: '0.5.0', newer: true, summary: 'It cuts faster.', why: null, method: 'pipx', here: true, page: null, finds: { newest: '0.5.0', newer: true } }), go: async (p) => { const check = p.locator('.state').getByRole('button', { name: 'Check for updates' }); if (await check.isVisible()) await check.click(); }, shows: (p) => p.locator('.state', { hasText: 'Rushes 0.5.0 is out' }) },
  { name: 'the sidebar as icons', hash: '#/', go: async (p) => { if (!(await p.locator('.sidebar.rail').count())) await button(p, 'Hide the sidebar').click(); }, shows: (p) => p.locator('.sidebar.rail'), only: 'desk' },
  { name: 'the navigation of a phone', hash: '#/', go: (p) => button(p, 'Open navigation').click(), shows: (p) => p.getByRole('dialog', { name: 'Navigation' }), only: 'phone' },
];

export const SCREENS = { desk: { width: 1600, height: 1000 }, phone: { width: 390, height: 844 } } as const;

/** From a new page to the state. Nothing moves when it returns. */
export async function open(page: Page, state: State): Promise<void> {
  await state.before?.(page);
  await page.goto(state.hash);
  await page.locator('.toolbar').first().waitFor(); // the page has drawn itself, and answers keys
  await page.evaluate(() => document.fonts.ready);
  await state.go?.(page);
  await expect(state.shows(page).first()).toBeVisible({ timeout: 30_000 });
  await page.waitForLoadState('networkidle', { timeout: 1500 }).catch(() => undefined); // a page that keeps asking (live numbers) is never quiet
}
