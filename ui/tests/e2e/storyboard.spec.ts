// The Storyboard tab (#849): watch the video before it is made, change it with the pointer or the keys, undo anything.
// The API is a small stand-in in this file (the mock server has no storyboard); the media are real, made with ffmpeg.
import { expect, test, type Page, type Route } from '@playwright/test';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'vite';
import { addUp, type Operation } from '../../src/lib/editLog';
import type { BoardDoc, Words } from '../../src/lib/storyboard';
import { faint } from './util';

const data = JSON.parse(readFileSync(new URL('../../../tests/data/storyboard-edits.json', import.meta.url), 'utf8'));
/** One conversation about the whole video, with what the real server answers after each step (tests/test_storyboard_strategy.py). */
const talked = JSON.parse(readFileSync(new URL('../../../tests/data/storyboard-strategy.json', import.meta.url), 'utf8')) as { board: unknown; cases: { name: string; entries: Record<string, unknown>; strategy: unknown }[] };
const sorted = (x: unknown): unknown => (x && typeof x === 'object' && !Array.isArray(x) ? Object.fromEntries(Object.entries(x).sort().map(([k, v]) => [k, sorted(v)])) : x);
function weighed(ops: Op[]) {
  const { entries } = addUp({}, ops as unknown as Operation[]);
  const said = (e: Record<string, unknown>) => JSON.stringify(sorted(Object.fromEntries(Object.entries(e).filter(([k]) => !k.startsWith('storyboard/')))));
  const found = talked.cases.find((c) => said(c.entries) === said(entries));
  if (!found) throw new Error('No recorded answer of the server for ' + said(entries));
  return found.strategy;
}
type Op = { op: string; say?: string; undo?: string; set?: { entry: string; to?: unknown; drop?: true }[] };
let dir = '';
/** The studio's own code, loaded as the build does (it reads the language files). */
let lib: typeof import('../../src/lib/storyboard');

test.skip(spawnSync('ffmpeg', ['-version']).status !== 0, 'needs ffmpeg');
test.beforeAll(async () => {
  const vite = await createServer({ server: { middlewareMode: true, ws: false, watch: null }, appType: 'custom', logLevel: 'error', optimizeDeps: { noDiscovery: true } });
  lib = await vite.ssrLoadModule('/src/lib/storyboard.ts') as typeof lib;
  await vite.close();
  dir = mkdtempSync(join(tmpdir(), 'board-'));
  const run = (...args: string[]) => execFileSync('ffmpeg', ['-v', 'error', '-y', ...args]);
  run('-f', 'lavfi', '-i', 'testsrc2=s=640x360:r=30:d=25', '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '15', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', join(dir, 'light.mp4'));
  run('-f', 'lavfi', '-i', 'sine=f=220:r=24000:d=25', '-ac', '1', join(dir, 'voice.wav'));
  run('-ss', '3', '-i', join(dir, 'light.mp4'), '-frames:v', '1', join(dir, 'still.jpg'));
});
test.afterAll(() => rmSync(dir, { recursive: true, force: true }));

const file = (key: string, duration: number) => ({ key, kind: 'video', duration, width: 640, height: 360, fps: 30, voice: true, light: [true] });

interface Board { ops: Op[]; posts: number; refuse: string | null; making: Record<string, unknown> | null; board: unknown; newest: string; ready: boolean; approves?: boolean; approved?: { ops: number; by: string } | null; sent?: unknown[]; talk?: boolean; offer?: unknown; offers?: { id: string; set: unknown[]; [k: string]: unknown }[]; more?: Record<string, unknown>; pages?: Record<string, unknown>; /** The next page: more about it, slow or refused in its light look, no picture taken. */ doc?: Record<string, unknown>; slow?: boolean; noLight?: boolean; noOwn?: boolean; /** The look at the server after a change never comes. */ deaf?: boolean; unclean?: Record<string, object>; fits?: Record<string, unknown>; ways?: Record<string, object>; words?: unknown;
  numbers?: object;
  plugins?: Record<string, unknown>;
  pluginResults?: Record<string, unknown>;
  pluginTaste?: { allow: string[] };
  owner?: boolean;
}
async function open(page: Page, o: Partial<Board> = {}, hash = 'storyboard'): Promise<Board> {
  const s: Board = { ops: [], posts: 0, refuse: null, making: null, board: data.board, newest: 'aaaaaaaa', ready: true, ...o };
  const json = (r: Route, body: unknown, status = 200) => r.fulfill({ status, contentType: 'application/json', body: JSON.stringify({ rushes_json: 1, command: 'x', warnings: [], error: null, ok: true, data: null, ...(body as object) }) });
  await page.route('**/api/contract', async (r) => {
    const got = await (await r.fetch()).json();
    got.data.serve.capabilities.storyboard = true;
    got.data.serve.capabilities.storyboard_approval = !!s.approves;
    await r.fulfill({ json: got });
  });
  await page.route('**/api/takes/sample-take/storyboard?**', (r) => {
    const stamp = `${!!s.offer}:${s.approved?.ops}:${s.ops.length}:${s.newest}:${s.ready}:${JSON.stringify(s.board).length}`;
    if (s.deaf && s.ops.length) return; // no answer: what shows is what the page itself knows
    if (!s.ready) return json(r, { data: { state: 'none', stamp: '', making: s.making } });
    if (new URL(r.request().url()).searchParams.get('stamp') === stamp) return json(r, { data: { same: true, stamp, making: s.making } });
    const pinned = s.ops.some((x) => x.say?.startsWith('Switched')) ? s.newest : 'aaaaaaaa';
    const words = Object.fromEntries(Object.entries(s.words ?? data.words).map(([id, w]) => [id, { ...(w as object), ...s.unclean?.[id] }])) as unknown as Words;
    const { entries } = addUp({}, JSON.parse(JSON.stringify(s.ops)) as Operation[]); // as sent: without empty fields
    const board = lib.fitted(lib.pictured(s.board as BoardDoc, entries), words, entries); // as the server: with every change
    return json(r, { data: {
      state: 'ready', stamp, making: s.making, rev: s.making ? s.newest : pinned, newest: s.newest, board, words, speaker: !!(s.fits ?? s.ways), captions: data.captions,
      files: { 'harbour.mov': file('h', 25), 'low-water.mp4': file('l', 25), ...s.more },
      pictures: ['harbour.mov', 'low-water.mp4', ...Object.keys(s.more ?? {})].map((f) => ({ file: f, kind: f.endsWith('.png') ? 'still' : 'clip', seconds: 25, of: f === 'harbour.mov' ? 'this take' : 'the style', ...(s.fits?.[f] ? { fit: s.fits[f] } : {}), ...s.ways?.[f] })),
      offers: (s.offers ?? []).filter((o) => !s.ops.some((x) => x.set?.some((c) => c.entry === `offers/${o.id}` || (o.set as { entry: string }[]).some((q) => q.entry === c.entry)))), log: { start: {}, operations: s.ops }, ...(s.talk ? { strategy: { ...(weighed(s.ops) as object), offer: s.offer ?? null } } : {}),
      numbers: s.numbers,
      ...(s.pages && { pages: s.pages }),
      ...(s.plugins && { plugins: Object.fromEntries(Object.entries(s.plugins).filter(([id]) => {
        const pick = addUp({}, s.ops as Operation[]).entries[`beats/${id}/plugin`] as { decision: string } | undefined;
        return !pick || pick.decision === 'use';
      })), plugin_owner: s.owner, plugin_results: s.pluginResults, plugin_taste: s.pluginTaste }),
      ...(s.approves ? { approval: { state: !s.approved ? 'none' : s.approved.ops === s.ops.length ? 'approved' : 'changed', seen: `0000000${s.ops.length}`, at: null, by: s.approved?.by ?? null, changes: s.approved && s.approved.ops !== s.ops.length ? [{ id: data.board.beats[1].id, n: 2, title: 'Tied to the wall', what: 'removed' }] : [] } } : {}),
    } });
  });
  await page.route('**/api/takes/sample-take/storyboard/edits?**', (r) => {
    s.posts++;
    if (s.refuse) return json(r, { ok: false, error: { kind: 'usage', message: s.refuse, fix: '' } }, 400);
    const body = r.request().postDataJSON() as { operations: Op[]; seen: number };
    s.ops = [...s.ops, ...body.operations.map((x) => ({ schema: 'rushes.edit_log/1', by: 'person', at: '2026-01-01T10:00:00Z', ...x }))];
    return json(r, { data: { operations: s.ops.slice(body.seen), total: s.ops.length } });
  });
  await page.route('**/api/takes/sample-take/storyboard/approve', (r) => {
    const body = r.request().postDataJSON();
    (s.sent ??= []).push(body);
    if (body.withdraw) s.approved = null;
    else if (body.seen !== `0000000${s.ops.length}`) return json(r, { ok: false, error: { kind: 'usage', message: 'The storyboard changed since you looked at it.', fix: '' } }, 400);
    else s.approved = { ops: s.ops.length, by: 'person' };
    return json(r, { data: { approved: !!s.approved } });
  });
  await page.route('**/api/takes/sample-take/storyboard/make', (r) => {
    s.making = r.request().postDataJSON().stop ? { ...s.making, state: 'stopped' } : { state: 'running', step: 'reading', started: 1, files: [{ name: 'harbour.mov', kind: 'video', duration: 25, words: null, pictures: false }], improved: 0, problems: [], error: '' };
    return json(r, { data: { making: s.making } }, 202);
  });
  const media = { mp4: [readFileSync(join(dir, 'light.mp4')), 'video/mp4'], wav: [readFileSync(join(dir, 'voice.wav')), 'audio/wav'], jpg: [readFileSync(join(dir, 'still.jpg')), 'image/jpeg'] } as const;
  await page.route('**/media/sample-take/@light/**', (r) => {
    const [body, contentType] = media[new URL(r.request().url()).pathname.split('.').pop() as keyof typeof media];
    const range = /bytes=(\d+)-(\d*)/.exec(r.request().headers().range ?? '');
    if (!range) return r.fulfill({ body, contentType, headers: { 'Accept-Ranges': 'bytes' } });
    const from = Number(range[1]);
    const to = Math.min(body.length - 1, range[2] ? Number(range[2]) : body.length - 1);
    return r.fulfill({ status: 206, body: body.subarray(from, to + 1), contentType, headers: { 'Accept-Ranges': 'bytes', 'Content-Range': `bytes ${from}-${to}/${body.length}` } });
  });
  await page.route('**/media/sample-take/@music/**', (r) => r.fulfill({ body: media.wav[0], contentType: 'audio/wav' }));
  await page.goto(`#/take/sample-take/talking-head/${hash}`);
  return s;
}
const names = (page: Page) => page.locator('.cell .name').allInnerTexts();
const part = (page: Page, name: string) => page.getByRole('button', { name: new RegExp(`^Part \\d+: ${name}`) });
const TITLES = ['Eleven years under water', 'Tied to the wall', 'The water goes down', 'Two old tractors'];

test('says at once when the video cannot start where a part was moved to', async ({ page }) => {
  const [a] = data.board.beats;
  await open(page, { unclean: { [a.id]: { no_start: [[2.4, 'runs_on']] } } });
  const note = page.getByText('There is no pause before the first word');
  await part(page, TITLES[0]).click();
  await expect(note).toHaveCount(0);
  await page.locator('.panel-body').hover();
  await page.getByRole('button', { name: 'Start one word later' }).click();
  await expect(note).toBeVisible();
  await expect(note).toContainText('Start at “The boat lay under the harbour …”');
  await note.getByRole('button', { name: /Start at/ }).press('Enter');
  await expect(note).toHaveCount(0);
  await page.locator('[data-command="board.undo"]').click();
  await expect(note).toBeVisible();
  await page.locator('[data-command="board.undo"]').click();
  await expect(note).toHaveCount(0);
});

test('repairs an opening with no safe start by moving the nearest clean part in one edit', async ({ page }) => {
  const first = data.board.beats[0];
  const out = data.board.left_out[0];
  await open(page, { unclean: {
    [first.id]: { no_start: [[first.at.t0, 'runs_on']] },
    [out.id]: { no_start: [[out.at.t0, 'runs_on']] },
  } });
  await page.getByRole('button', { name: /Start at “Nobody knew/ }).click();
  await expect.poll(() => names(page)).toEqual([TITLES[1], TITLES[0], ...TITLES.slice(2)]);
  await expect(page.getByText('There is no pause before the first word')).toHaveCount(0);
  await page.locator('[data-command="board.undo"]').click();
  await expect.poll(() => names(page)).toEqual(TITLES);
});

test('shows the video as parts with what is heard, seen and why', async ({ page }) => {
  await open(page);
  await expect(page.getByRole('tab', { name: 'Storyboard' })).toHaveAttribute('aria-selected', 'true');
  expect(await page.getByRole('tablist', { name: 'Views of this project' }).getByRole('tab').allInnerTexts()).toEqual(['Storyboard', 'Run', 'Review', 'Outputs']);
  await expect(page.getByLabel('Title of the video')).toHaveValue(data.board.title);
  expect(await names(page)).toEqual(TITLES);
  await part(page, 'Tied to the wall').click();
  const pane = page.getByRole('tabpanel');
  await expect(pane).toContainText('Nobody knew who had tied it to the wall.');
  await expect(pane).toContainText('Missing shot. The old iron ring in the harbour wall');
  await expect(pane).toContainText('The riddle that keeps you watching.');
  await expect(page.getByText('Missing shot: the old iron ring')).toHaveCount(0);
  await expect(page.locator('.btn.primary:visible')).toHaveCount(1);
  await expect(page.locator('body')).not.toContainText('beat:');
  await expect(page.getByText('A quick sketch without music.')).toBeVisible();
  // no picture for a thumbnail and no other title are made up
  await expect(page.getByText('Thumbnail idea')).toHaveCount(0);
});

for (const [w, h] of [[1920, 1080], [1080, 1920], [1080, 1080]]) {
  test(`the whole ${w} by ${h} chart fits the preview on desktop and phone`, async ({ page }) => {
    const tables = [{ file: 'tide.csv', rows: 3, columns: [{ name: 'hour', kind: 'number' }, { name: 'metres', kind: 'number' }] }];
    const row = { scene: { data: { kind: 'bars', file: 'tide.csv', title: 'High water', source: 'Harbour office', y: ['metres'] } } };
    const camera = { x: [[0, 0]], y: [[0, 0]], z: [[0, 1]] };
    const score = { w, h, fps: 30, frames: 1, palette: { paper: '#112233' }, camera, shapes: {}, nodes: [] };
    await page.route('**/storyboard/numbers?**', (r) => r.fulfill({ json: { ok: true, data: { tables, row, scene: { score } } } }));
    await open(page, { numbers: { tables, parts: {} } });
    for (const [width, height] of [[1440, 900], [390, 844]]) {
      await page.setViewportSize({ width, height });
      if (width === 390) await page.locator('.line').first().click();
      await page.getByRole('button', { name: 'Show numbers here' }).click();
      await page.getByLabel('What should it show?').fill('Water level by hour');
      await page.getByRole('button', { name: 'Make the picture' }).click();
      const canvas = page.getByLabel('The picture as it will play');
      await expect(canvas).toBeInViewport({ ratio: 0.99 });
      const box = (await canvas.boundingBox())!;
      expect(box.width / box.height).toBeCloseTo(w / h, 2);
      await page.getByRole('button', { name: 'Cancel', exact: true }).click();
    }
  });
}

test('a dialog over the picture can be clicked', async ({ page }) => {
  await open(page);
  await expect(page.locator('.screen > div > div').first()).toBeAttached();
  await page.getByRole('button', { name: /^More/ }).first().click();
  await page.getByRole('menuitem', { name: 'Rename project' }).click();
  const dialog = page.getByRole('dialog');
  const [d, s] = [(await dialog.boundingBox())!, (await page.locator('.screen').boundingBox())!];
  // the middle of the dialog where it lies over the picture belongs to the dialog, not to a layer of the player
  const x = (Math.max(d.x, s.x) + Math.min(d.x + d.width, s.x + s.width)) / 2;
  const y = (Math.max(d.y, s.y) + Math.min(d.y + d.height, s.y + s.height)) / 2;
  expect(x > s.x && x < s.x + s.width && y > s.y && y < s.y + s.height).toBe(true);
  expect(await page.evaluate(([x, y]) => !!document.elementFromPoint(x, y)?.closest('.screen'), [x, y])).toBe(false);
});

test('plays, and the part being played is the one that is shown', async ({ page }) => {
  await open(page);
  await expect(part(page, TITLES[0])).toHaveAttribute('aria-current', 'true');
  await part(page, TITLES[0]).click();
  await page.keyboard.press('Space');
  await expect(page.getByRole('button', { name: 'Pause', exact: true })).toBeVisible();
  await expect(part(page, TITLES[1])).toHaveAttribute('aria-current', 'true', { timeout: 15_000 });
  await page.keyboard.press('Space');
  await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeVisible();
});

test('remove, bring back, move and shorten with the pointer', async ({ page }) => {
  const s = await open(page);
  await part(page, TITLES[1]).click();
  await page.getByRole('button', { name: 'Remove', exact: true }).click();
  expect(await names(page)).toEqual([TITLES[0], TITLES[2], TITLES[3]]);
  await expect(page.locator('.last').getByText('Removed “Tied to the wall”')).toBeVisible();
  // what is out stays in reach where it was
  await page.getByRole('button', { name: 'Left out: Tied to the wall' }).click();
  await page.getByRole('button', { name: 'Bring back' }).click();
  expect(await names(page)).toEqual(TITLES);

  // drag the last part to the front
  const from = (await part(page, TITLES[3]).boundingBox())!;
  const to = (await part(page, TITLES[0]).boundingBox())!;
  await page.mouse.move(from.x + from.width / 2, from.y + 40);
  await page.mouse.down();
  await page.mouse.move(to.x + 60, to.y + 40, { steps: 6 });
  const moving = page.locator('.cell.lifted');
  expect((await moving.locator('.name').boundingBox())!.x).toBeGreaterThanOrEqual(from.x);
  expect((await moving.locator('.pic').boundingBox())!.x).toBeLessThan(to.x + 80);
  await page.mouse.move(to.x - from.width / 2 - 20, to.y + 40, { steps: 3 });
  await page.mouse.up();
  await expect.poll(() => names(page)).toEqual([TITLES[3], TITLES[0], TITLES[1], TITLES[2]]);

  // drag the end of the selected part
  await part(page, TITLES[0]).click();
  const grip = (await page.locator('.grip.end').boundingBox())!;
  await page.mouse.move(grip.x + 8, grip.y + 40);
  await page.mouse.down();
  await page.mouse.move(grip.x - 90, grip.y + 40, { steps: 8 });
  await page.mouse.up();
  await expect(page.locator('.last').getByText('Shortened “Eleven years under water”')).toBeVisible();
  await expect(page.locator('.heard .cut').first()).toBeVisible();
  await expect.poll(() => s.ops.filter((x) => x.say?.startsWith('Shortened')).length).toBe(1); // one drag is one edit
  const kinds = s.ops.flatMap((x) => x.set?.map((c) => c.entry) ?? []);
  expect(kinds[0]).toBe('storyboard/talking-head'); // the version the first edit was made on
  expect(kinds.filter((k) => k.startsWith('storyboard/'))).toHaveLength(1);
});

test('everything works from the keyboard, with undo and redo in any order', async ({ page }) => {
  const s = await open(page);
  await expect(part(page, TITLES[0])).toBeVisible();
  await page.keyboard.press('ArrowRight');
  await expect(part(page, TITLES[1])).toHaveAttribute('aria-current', 'true');
  await page.keyboard.press('Delete');
  expect(await names(page)).toHaveLength(3);
  await page.keyboard.press('Alt+ArrowLeft'); // what is selected now is the part after it
  expect(await names(page)).toEqual([TITLES[2], TITLES[0], TITLES[3]]);
  await page.keyboard.press('Shift+ArrowLeft');
  await page.keyboard.press('Shift+ArrowLeft');
  await expect(page.locator('.heard .cut')).toHaveCount(2);
  await expect.poll(() => s.ops.filter((x) => x.say?.startsWith('Shortened')).length).toBe(1); // steps in a row are one edit

  await page.keyboard.press('Control+z');
  await expect(page.locator('.heard .cut')).toHaveCount(0);
  await page.keyboard.press('Control+z');
  expect(await names(page)).toEqual([TITLES[0], TITLES[2], TITLES[3]]);
  await page.keyboard.press('Control+z');
  expect(await names(page)).toEqual(TITLES);
  await page.keyboard.press('Control+Shift+z');
  await page.keyboard.press('Control+Shift+z');
  expect(await names(page)).toEqual([TITLES[2], TITLES[0], TITLES[3]]);

  // the history undoes an older edit and leaves the later one alone
  await page.keyboard.press('h');
  await page.getByRole('button', { name: 'Undo: Removed “Tied to the wall”' }).click();
  expect(await names(page)).toEqual([TITLES[2], TITLES[0], TITLES[1], TITLES[3]]);
  await page.getByRole('button', { name: 'Put back: Removed “Tied to the wall”' }).click();
  expect(await names(page)).toEqual([TITLES[2], TITLES[0], TITLES[3]]);
  await expect(page.getByRole('tabpanel')).not.toContainText('/');
});

test('undoing a change a later one stands on names the later one and asks', async ({ page }) => {
  const id = data.board.beats[1].id;
  const at = (op: string, say: string, set: Op['set'], needs?: string[]) => ({ schema: 'rushes.edit_log/1', by: 'person', at: '2026-01-01T10:00:00Z', op, say, set, ...(needs ? { needs } : {}) });
  const s = await open(page, { ops: [
    at('one', 'Brought back “Tied to the wall”', [{ entry: `beats/${id}/keep`, to: { keep: true } }]),
    at('two', 'Moved “Tied to the wall”', [{ entry: `order/${id}`, to: { rank: 0.5 } }], [`beats/${id}/keep`]),
  ] as Op[] });
  const steps: Record<string, unknown>[] = [];
  await page.route('**/api/takes/sample-take/edits?**', async (r) => {
    if (r.request().method() !== 'POST') return r.fallback();
    const body = r.request().postDataJSON() as { op: string; agreed?: string[] };
    steps.push(body);
    const list = await (await r.fetch({ method: 'GET', postData: undefined })).json();
    const yes = !!body.agreed?.length;
    if (yes) s.ops = [...s.ops, { ...at('three', '', []), set: undefined, say: undefined, undo: ['one', 'two'] } as unknown as Op];
    await r.fulfill({ json: { ...list, data: { changed: yes, say: yes ? 'Undone: 2 changes.' : 'Undo both?', ops: ['one'], ask: yes ? [] : [{ op: 'two', say: 'Moved “Tied to the wall”', why: 'It needs a part this change brought back.' }], written: true, effect: null, edits: list.data } } });
  });
  await expect.poll(() => names(page).then((n) => n.length)).toBeGreaterThan(0);
  await page.keyboard.press('h');
  await page.getByRole('button', { name: 'Undo: Brought back “Tied to the wall”' }).click();
  const ask = page.getByRole('alertdialog');
  await expect(ask).toContainText('Moved “Tied to the wall”');
  expect(s.posts, 'nothing is undone before the answer').toBe(0);
  await ask.getByRole('button', { name: 'Undo both' }).click();
  await expect(page.getByRole('button', { name: /^Put back:/ })).toHaveCount(2);
  expect(steps.map((x) => x.agreed ?? [])).toEqual([[], ['two']]);
});

test('the title can be changed, and other titles and a thumbnail show only when there are some', async ({ page }) => {
  const board = { ...data.board, alternative_titles: ['One dry night', 'What the water hid'], thumbnail: { file: 'harbour.mov', time: 3, idea: 'The bare hull in the mud.', shot: 1 } };
  const s = await open(page, { board });
  await expect(page.getByText('The bare hull in the mud.')).toBeVisible();
  await page.getByRole('button', { name: 'One dry night' }).click();
  await expect(page.getByLabel('Title of the video')).toHaveValue('One dry night');
  await expect(page.getByRole('button', { name: data.board.title, exact: true })).toBeVisible(); // the first one stays in reach
  await page.getByLabel('Title of the video').fill('My own title');
  await page.keyboard.press('Enter');
  await expect.poll(() => s.ops.at(-1)?.set?.[0]).toEqual({ entry: 'title', to: 'My own title' });
  await page.keyboard.press('Control+z');
  await expect(page.getByLabel('Title of the video')).toHaveValue('One dry night');
});

test('a refused edit is taken back and says why', async ({ page }) => {
  const s = await open(page);
  s.refuse = 'This part is not in the storyboard any more.';
  await part(page, TITLES[1]).click();
  await page.getByRole('button', { name: 'Remove', exact: true }).click();
  await expect(page.locator('.last').getByText(s.refuse)).toBeVisible();
  expect(await names(page)).toEqual(TITLES);
  s.refuse = null;
  await page.getByRole('button', { name: 'Remove', exact: true }).click();
  await expect.poll(() => s.ops.length).toBe(2);
  await expect(page.getByText('This part is not in')).toHaveCount(0);
});

test('making one: nothing, then the files, then parts that can be looked at while it goes on', async ({ page }) => {
  await page.route('**/api/runs', route => route.fulfill({ json: {
    rushes_json: 1, command: 'serve runs', ok: true, warnings: [], data: [],
  } }));
  const s = await open(page, { ready: false });
  await expect(page.getByRole('heading', { name: 'See your video before it is made' })).toBeVisible();
  await page.getByRole('button', { name: 'Make storyboard' }).click();
  await expect(page.getByText('harbour.mov')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Watching and listening to your footage' })).toBeVisible();
  s.board = { ...data.board, title: '', point: '', questions: [], beats: data.board.beats.slice(0, 2).map((b: object) => ({ ...b, title: '', why: '' })), left_out: [] };
  s.ready = true;
  s.making = { ...s.making, step: 'sketch' };
  await expect(page.locator('.cell')).toHaveCount(2);
  await expect(page.getByText('Finding the story and the reasons')).toBeVisible();
  await expect(page.getByPlaceholder('The title comes next')).toBeVisible();
  await expect(page.locator('footer').getByText('Making the storyboard')).toBeVisible();
  s.board = data.board;
  s.newest = 'bbbbbbbb';
  await expect(page.locator('.cell')).toHaveCount(4);
  s.making = { ...s.making, state: 'done', step: 'done' };
  await expect(page.getByRole('button', { name: 'Make again' })).toBeVisible();
  await expect(page.locator('footer').getByText('Making the storyboard')).toHaveCount(0);
});

test('a newer version waits until it is asked for, and can be undone', async ({ page }) => {
  await open(page, { newest: 'bbbbbbbb' });
  await expect(page.getByText('Rushes has a newer version.')).toBeVisible();
  await page.getByRole('button', { name: 'Show it' }).click();
  await expect(page.getByText('Rushes has a newer version.')).toHaveCount(0);
  await expect(page.getByText('Switched to the newer version')).toBeVisible();
});

test('the toolbar has room for the four views on a small laptop', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await open(page);
  const lead = (await page.locator('.crumb').boundingBox())!;
  const tabs = (await page.getByRole('tablist', { name: 'Views of this project' }).boundingBox())!;
  const run = (await page.locator('.crumb .sw').boundingBox())!;
  expect(Math.max(lead.x + lead.width, run.x + run.width)).toBeLessThanOrEqual(tabs.x);
  await expect(page.getByTestId('project-name')).toBeInViewport();
});

test('a failed one says why and can be tried again', async ({ page }) => {
  await open(page, { ready: false, making: { state: 'failed', step: 'reading', started: 1, files: [], improved: 0, problems: [], error: 'No recording here opens.' } });
  await expect(page.getByRole('alert')).toContainText('No recording here opens.');
  await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible();
});

test('on a phone the picture stays in view while a part is changed', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, baseURL: test.info().project.use.baseURL });
  const page = await context.newPage();
  await page.goto('');
  const s = await open(page);
  const rows = page.locator('.line');
  await expect(rows).toHaveCount(4);
  await rows.nth(2).tap();
  await expect(page.getByText('Then the water went down in one night.')).toBeVisible();
  await page.getByRole('button', { name: 'Remove', exact: true }).tap();
  await expect(rows).toHaveCount(3);
  await expect(page.getByRole('group', { name: 'Video sketch' })).toBeInViewport({ ratio: 0.9 });
  await page.getByRole('button', { name: 'Undo', exact: true }).tap();
  await expect(rows).toHaveCount(4);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const small = await page.locator('.board button:visible').evaluateAll((all) => all.filter((b) => b.getBoundingClientRect().height < 40 && !b.classList.contains('link')).map((b) => b.textContent));
  expect(small).toEqual([]);
  expect((await page.getByLabel('Title of the video').boundingBox())!.height).toBeGreaterThanOrEqual(44);
  s.refuse = 'This part is not in the storyboard any more.';
  await page.getByRole('button', { name: 'Remove', exact: true }).tap();
  const line = page.locator('.last').getByText(s.refuse);
  await expect(line).toBeInViewport();
  expect(await page.locator('.last').evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
  await context.close();
});

test('footage for a missing shot is added from the part that needs it', async ({ page }) => {
  await open(page);
  await part(page, TITLES[1]).click();
  await page.getByRole('button', { name: 'Add footage' }).click();
  await expect(page).toHaveURL(/#\/new\/sample-take\/footage\/talking-head$/);
  await page.getByRole('button', { name: 'Back to the storyboard' }).click();
  await expect(page).toHaveURL(/#\/take\/sample-take\/talking-head\/storyboard$/);
});

test('approve builds the video, a change asks again, and the approval can be taken back', async ({ page }) => {
  const s = await open(page, { approves: true });
  const runs: unknown[] = [];
  await page.route('**/api/takes/sample-take/run', (r) => {
    runs.push(r.request().postDataJSON());
    return r.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ rushes_json: 1, command: 'serve run', ok: true, error: null, warnings: [], data: { run_id: 'r1', take: 'sample-take', profile: 'talking-head', state: 'done', argv: [] } }) });
  });
  const approve = page.getByRole('button', { name: 'Approve and build', exact: true });
  await expect(approve).toBeVisible();
  await expect(page.getByText('Nothing is rendered before you approve them.')).toBeVisible();
  await expect(page.getByText('The full edit follows these parts once you approve them.')).toBeVisible();
  await expect(page.locator('.btn.primary:visible')).toHaveCount(1);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/approve-none.png` });
  await approve.click();
  await expect.poll(() => runs.length).toBe(1);
  expect(runs[0]).toMatchObject({ profile: 'talking-head', storyboard: 'ask' });
  expect(s.sent).toEqual([{ profile: 'talking-head', seen: '00000000' }]);
  await page.goto('#/take/sample-take/talking-head/storyboard');
  await expect(page.locator('.approved')).toContainText('Approved');
  await expect(page.getByText('The full edit follows the parts you approved.')).toBeVisible();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/approve-done.png` });
  await part(page, TITLES[1]).click();
  await page.getByRole('button', { name: 'Remove', exact: true }).click();
  const again = page.getByRole('button', { name: 'Approve and build again' });
  await expect(again).toBeVisible({ timeout: 10_000 });
  await expect(page.getByText('Changed since you approved it: “Tied to the wall” (removed).')).toBeVisible();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/approve-changed.png` });
  await page.setViewportSize({ width: 393, height: 852 });
  await expect(again).toBeInViewport();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/approve-changed-phone.png` });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await again.click();
  await expect.poll(() => runs.length).toBe(2);
  await page.goto('#/take/sample-take/talking-head/storyboard');
  await page.getByRole('button', { name: 'Take it back' }).click();
  await expect(approve).toBeVisible();
  expect(s.sent?.at(-1)).toEqual({ profile: 'talking-head', withdraw: true });
});

// ---- deciding together what the video should be, as much or as little as the person wants ----
const ask = (page: Page) => page.getByTestId('agent-question');
const shot = async (page: Page, name: string) => { if (process.env.SHOTS) { await page.waitForTimeout(400); await page.screenshot({ path: `${process.env.SHOTS}/strategy-${name}.png` }); } };
async function level(page: Page, name: 'Hands-off' | 'Guided' | 'Hands-on') {
  await page.getByRole('button', { name: /^How often to ask/ }).click();
  await page.getByRole('radio', { name }).check();
  await page.keyboard.press('Escape');
}
const talk = (page: Page) => open(page, { talk: true, board: talked.board });
const asked = async (page: Page, what: string) => { await expect(ask(page)).toHaveCount(1); await expect(ask(page)).toContainText(what); };

test('hands-on decides one thing at a time, and the storyboard changes beside it', async ({ page }) => {
  const s = await talk(page);
  await level(page, 'Hands-on');
  await asked(page, 'What should somebody remember from this video?');
  await shot(page, 'hands-on');
  await ask(page).getByRole('button', { name: 'You decide' }).click();
  await asked(page, 'Who tied the boat to the wall?');
  await ask(page).getByRole('button', { name: 'You decide' }).click();
  await asked(page, 'What should it be called?');
  await ask(page).getByRole('button', { name: /^One dry night/ }).click();
  await expect(page.getByLabel('Title of the video')).toHaveValue('One dry night');
  await asked(page, 'How should it open?');
  // an option plays its own seconds
  await ask(page).getByRole('button', { name: 'Play: The water goes down' }).click();
  await expect(ask(page).getByRole('button', { name: 'Stop: The water goes down' })).toBeVisible();
  await shot(page, 'opening');
  expect(await names(page)).toEqual(TITLES);
  await ask(page).getByRole('button', { name: /^The water goes down/ }).click();
  await expect.poll(() => names(page)).toEqual([TITLES[2], TITLES[0], TITLES[1], TITLES[3]]);
  await asked(page, 'Should anything else go, or come back?');
  await shot(page, 'out');
  // less, then more, then less: no answer is lost, and nobody asks twice
  await level(page, 'Guided');
  await expect(ask(page)).toHaveCount(0);
  await level(page, 'Hands-on');
  await asked(page, 'Should anything else go, or come back?');
  await ask(page).getByRole('button', { name: 'Decide the rest for me' }).click();
  await expect(ask(page)).toHaveCount(0);
  await level(page, 'Hands-off');
  await page.getByRole('button', { name: '7 things decided about the video' }).click();
  await shot(page, 'decided');
  // taken back into the person's hands, at any level
  await page.getByRole('button', { name: 'Let me decide this: Opening' }).click();
  await ask(page).getByRole('button', { name: /^Eleven years under water/ }).click();
  await expect.poll(() => names(page)).toEqual(TITLES);
  await expect(page.getByLabel('Title of the video')).toHaveValue('One dry night');
  // and one undo takes back one answer
  await page.keyboard.press('ControlOrMeta+z');
  await expect.poll(() => names(page)).toEqual([TITLES[2], TITLES[0], TITLES[1], TITLES[3]]);
  // the page shows a step before the server has it
  await expect.poll(() => s.ops.filter((o) => o.say || o.undo).length).toBe(7);
});

test('guided asks only what it cannot know; hands-off asks nothing and says why', async ({ page }) => {
  const s = await talk(page);
  await asked(page, 'Who tied the boat to the wall?');
  await shot(page, 'guided');
  await level(page, 'Hands-off');
  await expect(ask(page)).toHaveCount(0);
  await page.getByRole('button', { name: '7 things decided about the video' }).click();
  await expect(page.getByTestId('agent-decided')).toContainText('It says what the video holds.');
  await shot(page, 'hands-off');
  expect(s.posts).toBe(0);
  await level(page, 'Guided');
  await ask(page).getByRole('button', { name: 'Write an answer' }).click();
  await page.getByLabel('Message to Rushes').fill('My grandfather.');
  await page.keyboard.press('Enter');
  await expect(ask(page)).toHaveCount(0);
  await expect.poll(() => s.making?.state).toBe('running'); // the storyboard is written again with that answer
});

test('decides on a phone', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, colorScheme: 'dark', baseURL: test.info().project.use.baseURL });
  const page = await context.newPage();
  await talk(page);
  await page.getByRole('button', { name: /^Agent/ }).click();
  await level(page, 'Hands-on');
  await asked(page, 'What should somebody remember from this video?');
  await shot(page, 'phone-point');
  await ask(page).getByRole('button', { name: 'You decide' }).tap();
  await asked(page, 'Who tied the boat to the wall?');
  await ask(page).getByRole('button', { name: 'You decide' }).tap();
  await ask(page).getByRole('button', { name: /^One dry night/ }).tap();
  await asked(page, 'How should it open?');
  await shot(page, 'phone-opening');
  const pick = ask(page).getByRole('button', { name: /^The water goes down/ });
  for (const b of [pick, ask(page).getByRole('button', { name: 'You decide' })]) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await pick.tap();
  await asked(page, 'Should anything else go, or come back?');
  await context.close();
});

test('the music can be heard before it is chosen, and the storyboard plays the choice', async ({ page }) => {
  const s = await talk(page);
  await level(page, 'Hands-on');
  await asked(page, 'What should somebody remember');
  await ask(page).getByRole('button', { name: 'You decide' }).click();
  await asked(page, 'Who tied the boat to the wall?');
  await ask(page).getByRole('button', { name: 'You decide' }).click();
  await ask(page).getByRole('button', { name: /^One dry night/ }).click();
  await asked(page, 'How should it open?');
  await ask(page).getByRole('button', { name: /^The water goes down/ }).click();
  await asked(page, 'Should anything else go, or come back?');
  await ask(page).getByRole('button', { name: 'Decide the rest for me' }).click();
  await expect(ask(page)).toHaveCount(0);
  await page.getByRole('button', { name: '7 things decided about the video' }).click();
  await page.getByRole('button', { name: 'Let me decide this: Sound' }).click();
  await asked(page, 'music');
  await shot(page, 'sound');
  const music: string[] = [];
  page.on('request', (r) => { if (r.url().includes('/@music/')) music.push(new URL(r.url()).pathname.split('/').pop()!); });
  await ask(page).getByRole('button', { name: /^Listen: Calm music/ }).click();
  await expect(ask(page).getByRole('button', { name: /^Stop: Calm music/ })).toBeVisible();
  await expect.poll(() => music).toContain('calm');
  await shot(page, 'sound-playing');
  await page.evaluate(() => performance.clearResourceTimings());
  await ask(page).getByRole('button', { name: /^Calm music/ }).click();
  await expect(ask(page)).toHaveCount(0);
  await expect(page.getByTestId('agent-decided')).toContainText('Calm music');
  await page.getByRole('button', { name: 'Play', exact: true }).first().click();
  await expect.poll(() => page.evaluate(() => [...performance.getEntriesByType('resource')].some((r) => r.name.includes('/@music/calm')))).toBe(true);
  await expect.poll(() => s.ops.at(-1)?.set?.map((c) => c.entry)).toEqual(expect.arrayContaining(['sound', 'strategy/sound']));
});

const offer = { what: 'sound', times: 3, keys: ['sound.music'], own: false, name: 'my-talking-head' };
async function learns(page: Page, s: Board) {
  const bodies: unknown[] = [];
  await page.route('**/api/profiles/*/learn', (r) => {
    if (r.request().method() !== 'POST') return r.fallback();
    bodies.push(r.request().postDataJSON());
    s.offer = null;
    return r.fulfill({ json: { rushes_json: 1, command: 'profile learn', ok: true, warnings: [], error: null, data: { rows: [], blocked_by_lock: [], rejected: [], takes: [], settled: [], profile: 'my-talking-head', written: ['sound.music'], undo: 1 } } });
  });
  await page.route('**/api/profiles/*/restore', (r) => { bodies.push('restored'); return r.fulfill({ json: { rushes_json: 1, command: 'profile restore', ok: true, warnings: [], error: null, data: {} } }); });
  return bodies;
}

test('the same answer three times is offered once to the profile, and taken back', async ({ page }) => {
  const s = await open(page, { talk: true, board: talked.board, offer });
  const bodies = await learns(page, s);
  await asked(page, 'the same answer in your last 3 videos');
  await shot(page, 'offer');
  await ask(page).getByRole('button', { name: 'Put it in my taste' }).click();
  await expect(page.getByTestId('agent-kept')).toContainText('is now part of my-talking-head');
  await asked(page, 'Who tied the boat to the wall?');
  await shot(page, 'offer-yes');
  await page.getByTestId('agent-kept').getByRole('button', { name: 'Undo' }).click();
  await expect(page.getByTestId('agent-kept')).toContainText('Taken back.');
  expect(bodies).toEqual([{ accept: ['sound.music'], name: 'my-talking-head' }, 'restored', { reject: ['sound.music'] }]);
  expect(s.posts).toBe(0); // this video is as it was
});

test('a profile that asks less says so, and the person’s own choice wins', async ({ page }) => {
  const starts = (name: string) => page.route('**/api/profiles', async (r) => {
    const got = await (await r.fetch()).json();
    got.data = got.data.map((p: { name: string }) => (p.name === 'talking-head' ? { ...p, level: name } : p));
    await r.fulfill({ json: got });
  });
  await starts('hands-off');
  await talk(page);
  await expect(page.getByTestId('agent-level')).toContainText('This taste starts hands-off. You usually work guided.');
  await expect(ask(page)).toHaveCount(0);
  await shot(page, 'level');
  await page.getByRole('button', { name: 'Work guided' }).click();
  await asked(page, 'Who tied the boat to the wall?');
  await expect(page.getByTestId('agent-level')).toHaveCount(0);
  await page.reload();
  await asked(page, 'Who tied the boat to the wall?');
});

test('sound, offer and level on a phone', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, colorScheme: 'dark', baseURL: test.info().project.use.baseURL });
  const page = await context.newPage();
  await page.route('**/api/profiles', async (r) => {
    const got = await (await r.fetch()).json();
    got.data = got.data.map((p: { name: string }) => (p.name === 'talking-head' ? { ...p, level: 'hands-off' } : p));
    await r.fulfill({ json: got });
  });
  const s = await open(page, { talk: true, board: talked.board, offer });
  await learns(page, s);
  await page.getByRole('button', { name: /^Agent/ }).click();
  await expect(page.getByTestId('agent-level')).toBeVisible();
  await shot(page, 'phone-level');
  for (const b of await page.getByTestId('agent-level').getByRole('button').all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await page.getByRole('button', { name: 'Work guided' }).tap();
  await asked(page, 'the same answer in your last 3 videos');
  await shot(page, 'phone-offer');
  await ask(page).getByRole('button', { name: 'No, keep asking' }).tap();
  await asked(page, 'Who tied the boat to the wall?');
  await page.getByRole('button', { name: '6 things decided about the video' }).tap();
  await page.getByRole('button', { name: 'Let me decide this: Sound' }).tap();
  await asked(page, 'music');
  await shot(page, 'phone-sound');
  expect((await ask(page).getByRole('button', { name: /^Listen: Calm music/ }).boundingBox())!.height).toBeGreaterThanOrEqual(44);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await context.close();
});

for (const [width, height] of [[1440, 900], [1024, 768], [390, 844]] as const) test(`every level fits and can be read at ${width} x ${height}`, async ({ browser }) => {
  const phone = width === 390;
  const context = await browser.newContext({ viewport: { width, height }, hasTouch: phone, isMobile: phone, colorScheme: 'dark', baseURL: test.info().project.use.baseURL });
  const page = await context.newPage();
  await talk(page);
  await expect(page.getByLabel('Title of the video')).toBeVisible();
  if (phone) await page.getByRole('button', { name: /^Agent/ }).click();
  else if (await page.getByRole('button', { name: 'Show the inspector' }).isVisible()) await page.getByRole('button', { name: 'Show the inspector' }).click();
  for (const name of ['Hands-off', 'Guided', 'Hands-on'] as const) {
    await level(page, name);
    await expect(ask(page)).toHaveCount(name === 'Hands-off' ? 0 : 1);
    await shot(page, `${name.toLowerCase()}-${width}`);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect(await faint(page.locator('aside.agent'))).toEqual([]);
    if (phone && name !== 'Hands-off') for (const b of await ask(page).getByRole('button').all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  await context.close();
});

test('says that a clip runs on into the next part, and why (#994)', async ({ page }) => {
  const own = data.board.beats[2];
  const on = { kind: 'clip', file: 'low-water.mp4', from: 3.5, hold: 0.8, runs_on: true, otherwise: { kind: 'speaker' }, more: [{ kind: 'clip', file: 'harbour.mov', from: 0, hold: 1.5, start: { word: 'water', t: 12.8 } }] };
  const why = 'low-water.mp4 runs on until harbour.mov comes, so that the speaker is not seen for only 0.8 s between them.';
  await open(page, { board: { ...data.board, beats: data.board.beats.map((b: { id: string }) => (b === own ? { ...own, seen: on, why } : b)) } });
  await page.locator('.cell').nth(2).click();
  await expect(page.getByText('runs on until harbour.mov comes').first()).toBeVisible();
  const rows = page.getByTestId('pictures').locator('.row');
  await expect(rows.nth(0)).toContainText('Runs on from the part before');
  await expect(rows.nth(1)).toContainText('harbour');
  await expect(rows.nth(1)).toContainText('From “water” on');
});

const A = data.board.beats[0].id as string, D = data.board.beats[3].id as string;
const said = data.words[A].words as [string, number, number][];
const over = (name: string, k: number, hold: number) => ({ kind: 'clip', file: name, from: 0, hold, start: { word: said[k][0], t: said[k][1] } });
const three = () => { const b = structuredClone(data.board); b.beats[0].seen = { ...over('low-water.mp4', 0, 0.6), more: [over('gulls.mp4', 3, 0.6), over('wall.mp4', 6, 0.6)], otherwise: { kind: 'speaker' } }; return b; };
const clips = { 'gulls.mp4': file('l', 25), 'wall.mp4': file('l', 25), 'map.png': { ...file('l', 6), kind: 'still' } };
const chosen = (s: Board) => { const row = s.ops.flatMap((x) => x.set ?? []).filter((c) => c.entry === `beats/${A}/seen`).at(-1)?.to as { seen: { file: string; hold: number; start: { word: string }; more?: { file: string; hold: number; start: { word: string } }[] } }; return [row.seen, ...(row.seen.more ?? [])]; };

test('every picture of a part can be changed, moved, shown longer and removed', async ({ page }) => {
  const s = await open(page, { board: three(), more: clips });
  await part(page, TITLES[0]).click();
  const box = page.getByTestId('pictures');
  await expect(box.locator('.row')).toHaveCount(3);
  await box.getByRole('button', { name: /gulls/ }).click();
  await box.getByRole('button', { name: 'Change picture' }).click();
  await box.getByRole('list', { name: 'Your pictures' }).getByRole('button', { name: /map/ }).click();
  await expect(box.locator('.row').nth(1)).toContainText('map');
  await expect.poll(() => chosen(s).map((x) => x.file)).toEqual(['low-water.mp4', 'map.png', 'wall.mp4']);
  await box.getByRole('group', { name: 'When it starts' }).getByRole('button', { name: 'Earlier' }).click();
  await expect.poll(() => chosen(s)[1].start.word).toBe(said[2][0]);
  await box.getByRole('button', { name: 'Longer' }).click();
  await expect.poll(() => chosen(s)[1].hold).toBeGreaterThan(0.6);
  await box.getByRole('button', { name: 'Remove' }).click();
  await expect(box.locator('.row')).toHaveCount(2);
  await page.locator('[data-command="board.undo"]').first().click();
  await expect(box.locator('.row')).toHaveCount(3);
});

test('a clip that runs through years shows its first and last picture, and the speaker can be hidden', async ({ page }) => {
  const words = structuredClone(data.words);
  words[A].times = [[said[4][1], said[0][1], said[8][2], 9999, 9999]]; // "today"
  const fits = { 'low-water.mp4': { run: [[0, 1880], [1, 2023]] } };
  const s = await open(page, { words, fits });
  await part(page, TITLES[0]).click();
  const box = page.getByTestId('pictures');
  await box.getByRole('button', { name: 'Add a picture' }).click();
  await box.getByRole('list', { name: 'Your pictures' }).getByRole('button', { name: /low water/ }).click();
  const row = box.locator('.row');
  const shown = () => { const [x] = chosen(s) as unknown as { from: number; hold: number; layout?: string }[]; return x; };
  await expect.poll(() => shown().from + shown().hold).toBeCloseTo(25, 1); // the end, not the beginning
  await expect(row).toContainText('to 2023');
  await expect(row.getByTestId('part-shown').locator('.thumb')).toHaveCount(2);
  const at = await row.getByTestId('part-shown').locator('img').evaluateAll((all) => all.map((i) => (i as HTMLImageElement).alt));
  expect(at[1]).toBe('Last picture, 2023');
  // the two pictures are asked for at the first and the last moment that shows
  const asked = await row.getByTestId('part-shown').locator('img').evaluateAll((all) => all.map((i) => Number(new URL((i as HTMLImageElement).src).searchParams.get('at'))));
  expect(asked[0]).toBe(shown().from);
  expect(asked[1]).toBe(25 - 0.5 / 30);
  await row.click();
  await box.getByRole('button', { name: 'Shorter' }).click();
  await expect.poll(() => shown().from + shown().hold).toBeCloseTo(25, 1); // still up to the end
  await shot(page, 'clip-years');
  await box.getByRole('button', { name: 'Earlier part' }).click();
  await expect(row).not.toContainText('2023');
  const from = shown().from;
  await box.getByRole('button', { name: 'Longer' }).click();
  await expect.poll(() => shown().from).toBe(from); // chosen by hand: it stays
  await expect(box.getByRole('button', { name: 'In front' })).toHaveAttribute('aria-pressed', 'true');
  await box.getByRole('button', { name: 'Hidden' }).click();
  await expect(row).toContainText('The speaker is hidden');
  await expect.poll(() => shown().layout).toBe('screen');
  await page.setViewportSize({ width: 393, height: 852 });
  await page.getByRole('button', { name: new RegExp(TITLES[0]) }).first().click();
  await row.scrollIntoViewIfNeeded();
  await expect(row).toHaveAttribute('aria-expanded', 'false'); // the narrow page is laid out anew
  await row.click();
  await box.getByRole('button', { name: 'Remove' }).scrollIntoViewIfNeeded();
  await shot(page, 'clip-years-phone');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('a start the final check would refuse is named, and the clip there still shows the years that fit', async ({ page }) => {
  const words = structuredClone(data.words), board = structuredClone(data.board);
  words[A].times = [[said[4][1], said[0][1], said[8][2], 9999, 9999]]; // "today"
  board.beats[0].seen = { ...over('low-water.mp4', 1, 6), from: 21.72, otherwise: { kind: 'speaker' } };
  const s = await open(page, { board, words, fits: { 'low-water.mp4': { run: [[0, 1880], [1, 2023]] } }, unclean: { [A]: { no_start: [[said[1][1], 'runs_on']] } } });
  await part(page, TITLES[0]).click();
  const row = page.getByTestId('pictures').locator('.row').first(), note = page.getByText('There is no pause before the first word');
  await expect(row).toContainText('to 2023');
  await expect(note).toHaveCount(0);
  await page.getByRole('button', { name: 'Start one word later' }).first().click();
  await expect(note).toContainText('Start at “');
  await page.getByRole('button', { name: 'End one word earlier' }).first().click();
  await expect(note).toHaveCount(1);
  await expect(row).toContainText('to 2023');
  await expect.poll(() => s.ops.flatMap((x) => x.set ?? []).filter((c) => /^beats/.test(c.entry)).map((c) => c.entry.split('/')[2])).toEqual(['start', 'fit', 'end', 'fit']);
  await shot(page, 'edge-and-years');
});

test('a clip still shows the years that fit after its part or the picture beside it changed', async ({ page }) => {
  const words = structuredClone(data.words), board = structuredClone(data.board);
  words[A].times = [[said[4][1], said[0][1], said[8][2], 9999, 9999]]; // "today"
  board.beats[0].seen = { ...over('low-water.mp4', 5, 1.5), from: 23.5, otherwise: { kind: 'speaker' } };
  const s = await open(page, { board, words, more: clips, fits: { 'low-water.mp4': { run: [[0, 1880], [1, 2023]] } } });
  await part(page, TITLES[0]).click();
  const box = page.getByTestId('pictures'), row = box.locator('.row').first();
  await expect(row).toContainText('to 2023');
  const earlier = page.getByRole('button', { name: 'End one word earlier' }).first();
  await earlier.click();
  await expect(row).toContainText('to 2023'); // at once, before anything is sent
  await expect.poll(() => s.ops.flatMap((x) => x.set ?? []).filter((c) => /^beats/.test(c.entry)).map((c) => c.entry.split('/')[2])).toEqual(['end', 'fit']); // no picture is written down
  await expect(row).not.toContainText('Shows 2015');
  await expect(box.getByRole('button', { name: 'As first proposed' })).toHaveCount(0); // nobody chose another picture
  await shot(page, 'shortened-years');
  await row.click();
  await box.getByRole('button', { name: 'Shorter' }).click();
  await expect(row).toContainText('to 2023'); // still not taken for a part chosen by hand
  await page.locator('[data-command="board.undo"]').first().click();
  await page.locator('[data-command="board.undo"]').first().click();
  await expect(row).toContainText('1.5 s. Shows 2015 to 2023');
  // a picture that was added before the part was shortened is taken back alone
  const say = () => s.ops.at(-1)?.say ?? '';
  await page.getByRole('button', { name: 'Add a picture' }).click();
  await box.getByRole('list', { name: 'Your pictures' }).getByRole('button', { name: /wall/ }).click();
  await expect.poll(say).toContain('Added');
  const added = s.ops.at(-1)!.op;
  await earlier.click();
  await expect.poll(say).toContain('Shortened');
  const between = s.ops.filter((x) => x.set).slice(-2).map((x) => x.set!.map((c) => c.entry.split('/')[2]));
  expect(between).toEqual([['seen', 'fit'], ['end', 'fit']]);
  s.ops = [...s.ops, { schema: 'rushes.edit_log/1', op: 'elsewhere', by: 'person', at: '2026-01-01T10:00:00Z', undo: added } as unknown as Op];
  await expect(box.locator('.row')).toHaveCount(1, { timeout: 15_000 }); // read again
  await expect(row).toContainText('to 2023');
  await expect(row).not.toContainText('Shows 2015');
  await expect(box.getByRole('button', { name: 'As first proposed' })).toHaveCount(0);
  await page.locator('[data-command="board.undo"]').first().click();
  await expect(row).toContainText('1.5 s. Shows 2015 to 2023');
  // a second picture over its end, and away again
  await page.getByRole('button', { name: 'Add a picture' }).click();
  await box.getByRole('list', { name: 'Your pictures' }).getByRole('button', { name: /gulls/ }).click();
  await expect(box.locator('.row')).toHaveCount(2);
  const mine = box.locator('.row').filter({ hasText: 'low water' });
  await expect(mine).toContainText('to 2023');
  await expect(box.getByRole('button', { name: 'As first proposed' })).toBeVisible();
});

test('two inserts of one file each say what they show', async ({ page }) => {
  const board = structuredClone(data.board);
  const over = (k: number, insert: string) => ({ kind: 'clip', file: 'low-water.mp4', from: 0, hold: 0.6, insert, start: { word: said[k][0], t: said[k][1] } });
  board.beats[0].seen = { ...over(0, 'alone'), more: [over(4, 'both')], otherwise: { kind: 'speaker' } };
  const run = [[0, 1880], [1, 2023]];
  await open(page, { board, ways: { 'low-water.mp4': { fit: { layout: 'screen', run }, fits: [{ insert: 'alone', phrases: [['one']], fit: { layout: 'screen', run } }, { insert: 'both', phrases: [['two']], fit: { layout: 'screen+cam' } }] } } });
  await part(page, TITLES[0]).click();
  const rows = page.getByTestId('pictures').locator('.row');
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText('The speaker is hidden');
  await expect(rows.nth(0)).toContainText('Shows 1880');
  await expect(rows.nth(1)).not.toContainText('The speaker is hidden');
  await expect(rows.nth(1)).not.toContainText('Shows 18');
  await rows.nth(1).click();
  await expect(page.getByTestId('pictures').getByRole('button', { name: 'In front' })).toHaveAttribute('aria-pressed', 'true');
  await shot(page, 'two-inserts');
});

test('pictures of the style and new files are offered, to take or to leave', async ({ page }) => {
  const seen = (id: string, f: string) => [{ entry: `beats/${id}/seen`, to: { seen: { kind: 'clip', file: f, from: 0, hold: 1, start: { word: data.words[id].words[1][0], t: data.words[id].words[1][1] } } } }];
  const offer = (id: string, of: string, f: string, at: string | null, more = {}) => ({ id, of, file: f, kind: f.endsWith('.png') ? 'still' : 'clip', part: at, word: at ? data.words[at].words[1][0] : '', from: 0, hold: 1, seconds: 1, instead: '', set: at ? seen(at, f) : [], ...more });
  const s = await open(page, { more: clips, offers: [offer('a1', 'style', 'gulls.mp4', A), offer('a2', 'style', 'wall.mp4', D), offer('a3', 'folder', 'map.png', null)] });
  await expect(page.getByText('1 new file in your footage')).toBeVisible();
  await page.getByRole('button', { name: '2 pictures of your taste are not in this storyboard' }).click();
  await expect(page.locator('body')).not.toContainText('undefined');
  expect(s.ops).toHaveLength(0); // looking changes nothing
  await part(page, TITLES[0]).click();
  const style = page.getByRole('region', { name: 'From your taste' });
  await expect(style).toContainText(`When “${data.words[A].words[1][0]}” is said`);
  await style.getByRole('button', { name: 'Show gulls' }).click();
  await expect(page.getByTestId('pictures').locator('.row')).toContainText('gulls');
  await expect(page.getByText('1 picture of your taste is not in this storyboard')).toBeVisible();
  await page.getByText('1 picture of your taste is not in this storyboard').click();
  await page.getByRole('button', { name: 'Leave out wall' }).click();
  await expect(page.getByText('of your taste')).toHaveCount(0);
  await page.getByRole('button', { name: 'Show map' }).click();
  await expect(page.getByTestId('pictures').locator('.row')).toContainText('map');
  // on a phone each of the lines at the top can be tapped
  s.ops = [];
  await page.setViewportSize({ width: 393, height: 852 });
  await page.reload();
  await page.getByText('1 new file in your footage').click();
  await page.getByText('2 pictures of your taste are not in this storyboard').click();
  await expect(page.getByRole('region', { name: 'From your taste' })).toBeVisible();
});

const TIDES = `<body style="margin:0;font:20px/1.6 sans-serif;background:#101418;color:#eee"><main style="max-width:760px;margin:40px auto"><h1>Tides of the bay</h1><p>${'The harbour wall keeps the water out for six hours and lets it in again before the boats come home. '.repeat(4)}</p><p id="k">Low water is at half past four.</p><p>${'The harbour wall keeps the water out for six hours and lets it in again before the boats come home. '.repeat(24)}</p></main></body>`;
/** The page as the server gives it (tests/test_storyboard_pages.py holds the real one): its picture is made here. */
async function site(page: Page, s: Board) {
  const own = await page.context().newPage();
  await own.setViewportSize({ width: 1280, height: 720 });
  await own.setContent(TIDES);
  const picture = await own.screenshot({ fullPage: true, type: 'jpeg' });
  const height = await own.evaluate(() => document.documentElement.scrollHeight);
  const k = await own.locator('#k').evaluate((e) => { const r = document.createRange(); r.selectNodeContents(e); const b = r.getBoundingClientRect(); return [b.x, b.y, b.width, b.height]; });
  await own.close();
  const doc = { id: 'eae8022619177ffe', kind: 'page', address: 'https://notes.example.org/tides', title: 'Tides of the bay', day: '2026-01-01', look: 'dark', width: 1280, height, frame: [1280, 720], zoom: 2.5, area: [0, 0, 1280, 720], size: [1920, 1080], notices: 1, missing: 0,
    lines: [{ text: 'Tides of the bay', box: [260, 82, 304, 44], area: [260, 0, 800, 450] }, { text: 'Low water is at half past four.', box: k, area: [222, k[1] - 220, 836, 470.25] }] };
  const asked = Object.assign([] as Record<string, unknown>[], { k });
  const reply = (r: Route, body: unknown, status = 200) => r.fulfill({ status, contentType: 'application/json', body: JSON.stringify({ rushes_json: 1, command: 'x', warnings: [], error: null, ok: true, data: null, ...(body as object) }) });
  s.more = { ...s.more, 'page-a.png': { ...file('p', 0), kind: 'still' }, 'page-b.png': { ...file('p', 0), kind: 'still' } };
  await page.route('**/api/takes/sample-take/storyboard/page', async (r) => {
    const body = r.request().postDataJSON();
    asked.push(body);
    if (body.look === 'light' && s.slow) await new Promise((done) => setTimeout(done, 700));
    if (body.look === 'light' && s.noLight) return reply(r, { ok: false, error: { kind: 'usage', message: 'The page took too long to answer.', fix: 'Use a screenshot of your own instead.' } }, 400);
    if (body.address?.includes('192.0.2')) return reply(r, { ok: false, error: { kind: 'usage', message: 'This address is in a private network. Rushes opens public pages only.', fix: 'Use a screenshot of your own instead.' } }, 400);
    return reply(r, { data: { ...doc, look: body.look ?? 'dark', ...s.doc } });
  });
  await page.route('**/api/takes/sample-take/storyboard/page/own?**', (r) => { asked.push({ own: r.request().method() });
    if (s.noOwn) return reply(r, { ok: false, error: { kind: 'usage', message: 'This is not a picture.', fix: 'Use a PNG, JPEG or WebP file.' } }, 400);
    const refused = r.request().url().includes('192.0.2');
    return reply(r, { data: { ...doc, kind: 'screenshot', lines: [], notices: 0, ...(refused && { address: '', title: 'Your screenshot', note: 'The address was not kept with it: Rushes keeps only addresses of public pages, without a sign-in.' }) } }); });
  await page.route('**/api/takes/sample-take/storyboard/page/shot', (r) => {
    const body = r.request().postDataJSON(), name = body.line === undefined ? 'page-b.png' : 'page-a.png';
    asked.push(body);
    const shot = { file: name, kind: 'page', address: doc.address, title: doc.title, day: doc.day, look: 'dark', sharp: true, from: { id: doc.id, area: body.area, line: body.line ?? null } };
    s.pages = { ...s.pages, offers: [], shots: { ...(s.pages!.shots as object), [name]: shot } };
    return reply(r, { data: shot });
  });
  await page.route('**/media/sample-take/@page/**', (r) => r.fulfill({ contentType: 'image/jpeg', body: picture }));
  return asked;
}
const CAN = { offers: [], can: { ok: true, why: '', fix: '' }, shots: {} };
const boatPage = { id: 'c0ffee00', of: 'page', address: 'https://notes.example.org/tides', name: 'notes.example.org/tides', part: A, word: said[1][0], t: said[1][1], why: 'the address is said here; it may be spelled another way', heard: true, seconds: 3 };

test('a page is shown on a part: its address, the line to mark, the word it lands on; removed and undone', async ({ page }) => {
  const s = await open(page, { pages: CAN });
  const asked = await site(page, s);
  await part(page, TITLES[0]).click();
  await page.getByRole('button', { name: 'Show a page' }).click();
  const box = page.getByRole('dialog', { name: 'Show a page' });
  await box.getByLabel('Address of the page').fill('http://192.0.2.4/');
  await box.getByRole('button', { name: 'Open the page' }).click();
  await expect(box.getByRole('alert')).toHaveText('This address is in a private network. Rushes opens public pages only. Use a screenshot of your own instead.');
  await box.getByLabel('Address of the page').fill('notes.example.org/tides');
  await box.getByRole('button', { name: 'Open the page' }).click();
  await expect(box.getByRole('img', { name: 'The page Tides of the bay' })).toBeVisible();
  await expect(box).toContainText('A cookie notice was taken off the picture; nothing was accepted');
  expect(s.ops).toHaveLength(0);
  // a click on the line marks it and goes there
  const at = await box.getByRole('img').boundingBox();
  await page.mouse.click(at!.x + at!.width * 0.3, at!.y + (at!.width / 1280) * (asked.k[1] + 8));
  await expect(box.getByTestId('page-mark')).toBeVisible();
  await expect(box).toContainText('Low water is at half past four.');
  // the same by its words
  await box.getByRole('button', { name: 'Mark nothing' }).click();
  await expect(box.getByTestId('page-mark')).toHaveCount(0);
  await box.getByPlaceholder('Click a line, or type its words').fill('half past');
  await box.getByRole('list', { name: 'Lines of the page' }).getByRole('button').click();
  await expect(box.getByTestId('page-mark')).toBeVisible();
  await shot(page, 'page-picker');
  await box.getByLabel('Shows when this is said').selectOption({ index: 2 });
  await box.getByRole('button', { name: 'Show it', exact: true }).click();
  await expect(box).toHaveCount(0);
  const pictures = page.getByTestId('pictures').locator('.row');
  await expect(pictures).toContainText('The page “Tides of the bay” (notes.example.org, 2026-01-01)');
  expect(asked.at(-1)).toMatchObject({ page: 'eae8022619177ffe', line: 1 });
  await expect.poll(() => chosen(s).map((x) => [x.file, x.start.word])).toEqual([['page-a.png', said[2][0].replace(/[.,;:!?]+$/, '')]]);
  // the part that is shown can be changed later: it opens where it was left
  await pictures.click();
  await page.getByRole('button', { name: 'Change the part of the page' }).click();
  await expect(box.getByTestId('page-mark')).toBeVisible();
  await box.getByRole('group', { name: 'The page.' }).focus();
  for (let k = 0; k < 6; k++) await page.keyboard.press('ArrowDown');
  await expect(box.getByTestId('page-mark')).toHaveCount(0); // a line that is out of the part is not marked
  await box.getByRole('button', { name: 'Show it', exact: true }).click();
  await expect.poll(() => chosen(s).map((x) => x.file)).toEqual(['page-b.png']);
  if ((await pictures.getAttribute('aria-expanded')) !== 'true') await pictures.click();
  await page.getByTestId('pictures').getByRole('button', { name: 'Remove' }).click();
  await expect(pictures).toHaveCount(0);
  await page.locator('[data-command="board.undo"]').first().click();
  await expect(pictures).toHaveCount(1);
});

test('a page that is named is suggested, and an address that was only heard says so', async ({ page }) => {
  const s = await open(page, { pages: { ...CAN, offers: [boatPage] } });
  const asked = await site(page, s);
  await part(page, TITLES[0]).click();
  const named = page.getByRole('region', { name: 'Pages you name' });
  await expect(named).toContainText(`When “${said[1][0]}” is said: the address is said here; it may be spelled another way`);
  expect(asked).toHaveLength(0); // a suggestion opens nothing
  // one that was only heard is not opened before somebody has looked at how it is spelled
  await named.getByRole('button', { name: 'Look at notes.example.org/tides' }).click();
  const box = page.getByRole('dialog', { name: 'Show a page' });
  await expect(box).toContainText('Rushes heard this address. Check how it is spelled before you open it.');
  await expect(box.getByLabel('Address of the page')).toHaveValue('https://notes.example.org/tides');
  expect(asked).toHaveLength(0);
  await box.getByRole('button', { name: 'Cancel' }).click();
  await named.getByRole('button', { name: 'Leave out notes.example.org/tides' }).click();
  await expect(named).toHaveCount(0);
  await expect.poll(() => s.ops.at(-1)?.set?.[0].entry).toBe('offers/c0ffee00');
});

test('where an address cannot be opened a screenshot can be used, also on a phone', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 393, height: 852 }, hasTouch: true, isMobile: true, colorScheme: 'dark', baseURL: test.info().project.use.baseURL });
  const page = await context.newPage();
  const s = await open(page, { pages: { ...CAN, can: { ok: false, why: 'Rushes opens a page by its address on Linux only.', fix: 'Use a screenshot of your own instead.' } } });
  const asked = await site(page, s);
  await page.getByRole('button', { name: new RegExp(TITLES[0]) }).first().tap();
  await page.getByRole('button', { name: 'Show a page' }).tap();
  const box = page.getByRole('dialog', { name: 'Show a page' });
  await expect(box.getByRole('alert')).toContainText('on Linux only. Use a screenshot of your own instead.');
  await expect(box.getByRole('button', { name: 'Open the page' })).toBeDisabled();
  const chooser = page.waitForEvent('filechooser');
  await box.getByRole('button', { name: 'Use my own screenshot' }).tap();
  await (await chooser).setFiles({ name: 'own.png', mimeType: 'image/png', buffer: Buffer.from('x') });
  await expect(box).toContainText('Your screenshot');
  await expect(box).toContainText('so it will look soft');
  expect([...asked]).toEqual([{ own: 'PUT' }]);
  await box.getByRole('button', { name: 'Closer' }).tap();
  await shot(page, 'page-picker-phone');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(393);
  expect(await faint(box)).toEqual([]);
  // polled: the button tapped last is a little smaller until it has sprung back
  for (const b of await box.getByRole('button').all()) await expect.poll(async () => (await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await box.getByRole('button', { name: 'Show it', exact: true }).tap();
  await expect(box).toHaveCount(0);
  await expect.poll(() => s.ops.length).toBeGreaterThan(0);
  await expect.poll(() => chosen(s).map((x) => x.file)).toEqual(['page-b.png']);
  await context.close();
});

test('a picture that was left out or taken is gone from the offers at once, before the server is asked again', async ({ page }) => {
  const seen = (f: string) => [{ entry: `beats/${A}/seen`, to: { seen: { kind: 'clip', file: f, from: 0, hold: 1, start: { word: said[1][0], t: said[1][1] } } } }];
  const offer = (id: string, f: string) => ({ id, of: 'style', file: f, kind: 'clip', part: A, word: said[1][0], from: 0, hold: 1, seconds: 1, instead: '', set: seen(f) });
  await open(page, { more: clips, offers: [offer('a1', 'gulls.mp4'), offer('a2', 'wall.mp4')], deaf: true });
  await part(page, TITLES[0]).click();
  await page.getByRole('button', { name: 'Leave out wall' }).click();
  await expect(page.getByRole('button', { name: 'Leave out wall' })).toHaveCount(0, { timeout: 1000 });
  await expect(page.getByText('1 picture of your taste is not in this storyboard')).toBeVisible({ timeout: 1000 });
});

test('a taken picture is gone from the offers at once', async ({ page }) => {
  const seen = { seen: { kind: 'clip', file: 'gulls.mp4', from: 0, hold: 1, start: { word: said[1][0], t: said[1][1] } } };
  await open(page, { more: clips, deaf: true, offers: [{ id: 'a1', of: 'style', file: 'gulls.mp4', kind: 'clip', part: A, word: said[1][0], from: 0, hold: 1, seconds: 1, instead: '', set: [{ entry: `beats/${A}/seen`, to: seen }] }] });
  await part(page, TITLES[0]).click();
  await page.getByRole('button', { name: 'Show gulls' }).click();
  await expect(page.getByTestId('pictures').locator('.row')).toContainText('gulls');
  await expect(page.getByRole('region', { name: 'From your taste' })).toHaveCount(0, { timeout: 1000 });
});

async function picker(page: Page, o: Partial<Board> = {}) {
  const s = await open(page, { pages: CAN, ...o });
  const asked = await site(page, s);
  await part(page, TITLES[0]).click();
  await page.getByRole('button', { name: 'Show a page' }).click();
  const box = page.getByRole('dialog', { name: 'Show a page' });
  const go = async (address: string) => { await box.getByLabel('Address of the page').fill(address); await box.getByRole('button', { name: 'Open the page' }).click(); };
  return { s, asked, box, go, dark: box.getByRole('button', { name: 'Dark' }), light: box.getByRole('button', { name: 'Light' }), show: box.getByRole('button', { name: 'Show it', exact: true }), sheet: box.getByRole('img', { name: /^The page/ }) };
}

test('the look that is pressed is the look of the page that shows', async ({ page }) => {
  const { s, box, go, dark, light, sheet } = await picker(page, { slow: true });
  await go('notes.example.org/tides');
  await expect(sheet).toBeVisible();
  await light.click();
  await expect(box.getByRole('status')).toHaveText('Opening the page');
  await expect(dark).toBeDisabled(); // while it opens nothing else can be asked for
  await expect(sheet).toBeVisible();
  await expect(light).toHaveAttribute('aria-pressed', 'true');
  await dark.click();
  await expect(sheet).toBeVisible();
  s.noLight = true;
  await light.click();
  await expect(box.getByRole('alert')).toContainText('The page took too long to answer.');
  await expect(sheet).toBeVisible(); // the page as it was, and it is dark
  await expect(dark).toHaveAttribute('aria-pressed', 'true');
});

test('after another address was refused the first page can not be shown by mistake', async ({ page }) => {
  const { s, box, go, show, sheet } = await picker(page);
  await go('notes.example.org/tides');
  await expect(sheet).toBeVisible();
  await go('http://192.0.2.4/');
  await expect(box.getByRole('alert')).toContainText('private network');
  await expect(sheet).toHaveCount(0);
  await expect(show).toBeDisabled();
  // the advised way out works, and says that the address was not kept
  const own = async () => { const chooser = page.waitForEvent('filechooser'); await box.getByRole('button', { name: 'Use my own screenshot' }).click(); await (await chooser).setFiles({ name: 'own.png', mimeType: 'image/png', buffer: Buffer.from('x') }); };
  await own();
  await expect(sheet).toBeVisible();
  await expect(box.getByRole('alert')).toHaveCount(0);
  await expect(box).toContainText('The address was not kept with it');
  await expect(show).toBeEnabled();
  await shot(page, 'page-picker-own');
  s.noOwn = true;
  await own();
  await expect(box.getByRole('alert')).toContainText('This is not a picture.');
  await expect(show).toBeDisabled();
});

test('a notice that may remain and an end that is missing are said', async ({ page }) => {
  const { box, go, sheet } = await picker(page, { doc: { notices: 0, notice_left: true, cut_off: true } });
  await go('notes.example.org/tides');
  await expect(sheet).toBeVisible();
  await expect(box).toContainText('A cookie notice may still be in the picture');
  await expect(box).toContainText('The page is longer than Rushes keeps');
  await shot(page, 'page-picker-notice');
});

test('a title with an emoji where it is cut is saved whole', async ({ page }) => {
  const title = 'a'.repeat(59) + '😀' + 'b'.repeat(19) + '😀' + 'c';
  const { s, go, show, sheet } = await picker(page, { doc: { title } });
  await go('notes.example.org/tides');
  await expect(sheet).toBeVisible();
  await page.route('**/storyboard/page/shot', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ rushes_json: 1, command: 'x', warnings: [], error: null, ok: true, data: { file: 'page-b.png', kind: 'page', address: 'https://notes.example.org/tides', title, day: '2026-01-01', look: 'dark', sharp: true, from: { id: 'eae8022619177ffe', area: [0, 0, 1280, 720], line: null } } }) }));
  await show.click();
  await expect.poll(() => s.ops.length).toBeGreaterThan(0);
  expect(JSON.stringify(s.ops)).not.toMatch(/\\ud[89a-f][0-9a-f]{2}/i); // JSON writes half a character as an escape, a whole one as itself
  expect(JSON.stringify(s.ops)).toContain('😀');
});

test('a page that was opened again since is not marked on its old line', async ({ page }) => {
  const b = structuredClone(data.board);
  b.beats[0].seen = { kind: 'still', file: 'page-a.png', from: 0, hold: 2, start: { word: said[0][0], t: said[0][1] }, otherwise: { kind: 'speaker' } };
  const from = { id: 'eae8022619177ffe', area: [0, 0, 640, 360], line: 7, sent: 'old' };
  const { sheet, box } = await (async () => {
    const s = await open(page, { board: b, doc: { sent: 'new' }, pages: { ...CAN, shots: { 'page-a.png': { file: 'page-a.png', kind: 'page', address: 'https://notes.example.org/tides', title: 'Tides', day: '2026-01-01', look: 'dark', sharp: true, from } } } });
    await site(page, s);
    await part(page, TITLES[0]).click();
    await page.getByTestId('pictures').locator('.row').click();
    await page.getByRole('button', { name: 'Change the part of the page' }).click();
    const box = page.getByRole('dialog', { name: 'Show a page' });
    return { box, sheet: box.getByRole('img', { name: /^The page/ }) };
  })();
  await expect(sheet).toBeVisible();
  await expect(box.getByTestId('page-mark')).toHaveCount(0);
});

test.describe('plugin choices', () => {
  const key = data.board.beats[0].id;
  const entry = 'beats/' + key + '/plugin';
  const suggestion = {
    id: 'graphics/cinetic', name: 'Cinetic', ready: true, installable: false, version: '3.0.0', files_sha256: 'aa',
    reason: 'An opening title tells viewers why this boat matters before the interview begins.',
    alternative: 'Start with the harbour shot.', params: { title: 'Eleven years under water' },
  };
  const choice = (s: Board) => addUp({}, s.ops as Operation[]).entries[entry];

  test.beforeEach(async ({ page }) => {
    await page.route('**/api/plugins/samples/cinetic.webp*', r => r.fulfill({
      path: join(process.cwd(), '../src/rushes/data/plugin-samples/cinetic.webp'), contentType: 'image/webp',
    }));
  });

  test('installation does not choose a plugin, and only Use requests a preview', async ({ page }) => {
    let drawn = 0;
    await page.route('**/api/takes/sample-take/storyboard/plugin/*', r => {
      drawn++;
      expect(new URL(r.request().url()).searchParams.get('profile')).toBe('talking-head');
      return r.fulfill({ path: join(dir, 'still.jpg'), contentType: 'image/jpeg' });
    });
    const plugins = { [key]: { ...suggestion, ready: false, installable: true, download_bytes: 50e6 } };
    await page.route('**/api/plugins', r => {
      expect(r.request().postDataJSON()).toEqual({ id: suggestion.id, action: 'install' });
      Object.assign(plugins[key], { ready: true, installable: false });
      return r.fulfill({ json: { ok: true, data: { state: 'done', run_id: 'install' } } });
    });
    const s = await open(page, { owner: true, plugins, approves: true });
    const card = page.getByRole('region', { name: 'Cinetic for this part' });
    await expect(card.locator('img[data-product="graphics/cinetic"]')).toHaveAttribute('alt', '');
    await expect(card).toContainText(suggestion.reason);
    await expect(card).toContainText(suggestion.alternative);
    await expect(card).toContainText('No estimate yet');
    const use = card.getByRole('button', { name: 'Use Cinetic' });
    await expect(use).toHaveCount(0);
    await card.getByRole('button', { name: /Install here.*50 MB/ }).click();
    await expect(use).toBeEnabled();
    await expect(card).toContainText('Example');
    expect(drawn).toBe(0);
    expect(s.posts).toBe(0);
    const fallback = card.getByRole('checkbox', { name: /if drawing fails/ });
    await expect(fallback).not.toBeChecked();
    await fallback.check();
    await use.click();
    await expect(card.getByRole('img', { name: /Cinetic drawing/ })).toBeVisible();
    await expect.poll(() => drawn).toBe(1);
    expect(choice(s)).toEqual({ id: suggestion.id, decision: 'use', fallback: 'recording' });
    await page.locator('[data-command="board.undo"]').click();
    await expect(use).toBeEnabled();
    expect(choice(s)).toBeUndefined();
    await expect(fallback).not.toBeChecked();
  });

  test('all three ways to decline survive a refresh and can be undone', async ({ page }) => {
    const s = await open(page, { owner: true, plugins: { [key]: suggestion } });
    for (const [decision, name] of [['scene', 'Just this scene'], ['video', 'For this video'], ['always', 'Always']]) {
      await page.getByRole('button', { name: /Don’t suggest Cinetic/ }).click();
      await page.getByRole('button', { name: new RegExp('^' + name) }).click();
      const undo = page.getByRole('button', { name: 'Undo this choice' });
      await expect(undo).toBeEnabled();
      expect(choice(s)).toEqual({ id: suggestion.id, decision, fallback: 'stop' });
      await page.reload();
      await expect(page.getByRole('region', { name: 'Plugin choice' })).toContainText('Keeping the recording');
      await expect(page.getByRole('button', { name: 'Use Cinetic' })).toHaveCount(0);
      await undo.click();
      await expect(page.getByRole('button', { name: 'Use Cinetic' })).toBeEnabled();
      expect(choice(s)).toBeUndefined();
    }
  });

  test('Bloodshot stays optional, previews the layers and names the version that drew them', async ({ page }) => {
    const scene = {
      ...suggestion, id: 'graphics/bloodshot', name: 'Bloodshot', licence: 'MIT', version: '0.1.0',
      reason: 'You asked for 3D, so Bloodshot can show three example layers coming apart.',
      alternative: 'Keep the recording or add your own picture of the layers.', params: { order: '312', spacing: 0.45 },
    };
    const image = join(process.cwd(), '../src/rushes/data/plugin-samples/bloodshot.webp');
    let draws = 0;
    await page.route('**/api/plugins/samples/bloodshot.webp*', r => r.fulfill({ path: image, contentType: 'image/webp' }));
    await page.route('**/api/takes/sample-take/storyboard/plugin/*', r => {
      draws++;
      return r.fulfill({ path: image, contentType: 'image/webp' });
    });
    const s = await open(page, { owner: true, plugins: { [key]: scene } });
    const card = page.getByRole('region', { name: 'Bloodshot for this part' });
    await expect(card.getByRole('img', { name: 'Bloodshot', exact: true })).toHaveCSS('height', '30px');
    await expect(card.getByText('Bloodshot', { exact: true })).toHaveCount(0);
    await expect(card).toContainText(scene.reason);
    await expect(card).toContainText('Front to back · 3, 1, 2');
    await expect(card).toContainText(scene.alternative);
    await card.getByRole('button', { name: 'Keep the recording' }).click();
    await expect(page.getByRole('region', { name: 'Plugin choice' })).toContainText('You hid Bloodshot for this scene.');
    await page.getByRole('button', { name: 'Undo this choice' }).click();
    await expect(card.getByText('Example', { exact: true })).toBeVisible();
    expect(draws).toBe(0);
    await card.getByRole('button', { name: 'Use Bloodshot' }).click();
    await expect(card.getByText('Three layers in 3D')).toBeVisible();
    expect(draws).toBe(1);
    expect(choice(s)).toEqual({ id: scene.id, decision: 'use', fallback: 'stop' });
    s.pluginResults = { [key]: { suggested: scene.id, used: scene.id, reason: scene.reason, version: scene.version, licence: scene.licence } };
    await page.reload();
    await expect(page.getByRole('region', { name: 'Plugin in the finished video' })).toContainText('Used Bloodshot 0.1.0 · MIT');
  });

  test('the orbit example plays locally and choosing it draws the project scene', async ({ page }) => {
    const scene = {
      ...suggestion, id: 'graphics/bloodshot', name: 'Bloodshot', version: '0.1.0',
      template: 'orbit/clean', description: 'Add a 3D planet with orbiting rings and satellites.', params: {},
      reason: 'Bloodshot can show rings and satellites orbiting a planet in 3D.', alternative: 'Keep the recording.',
    };
    await page.route('**/api/takes/sample-take/storyboard/plugin/*', r => r.fulfill({ path: join(dir, 'still.jpg'), contentType: 'image/jpeg' }));
    const s = await open(page, { owner: true, plugins: { [key]: scene } });
    const card = page.getByRole('region', { name: 'Bloodshot for this part' });
    await expect(card.locator('video')).toHaveAttribute('poster', /bloodshot\.webp/);
    await expect(card).toContainText(scene.description);
    await card.scrollIntoViewIfNeeded();
    await card.getByRole('button', { name: 'Pause the Bloodshot example' }).click();
    await expect(card.locator('video')).toHaveJSProperty('paused', true);
    expect(choice(s)).toBeUndefined();
    await card.getByRole('button', { name: 'Use Bloodshot' }).click();
    await expect(card.getByRole('img', { name: 'Bloodshot drawing of 3D orbit' })).toBeVisible();
    await expect(card.locator('video')).toHaveCount(0);
  });

  test('a finished edit can explain a fallback without offering an unavailable plugin', async ({ page }) => {
    const why = 'The plugin could not finish drawing the title.';
    await open(page, {
      plugins: { [key]: { ...suggestion, ready: false } },
      pluginResults: { [key]: { suggested: suggestion.id, used: 'recording', why, reason: suggestion.reason } },
    });
    const proof = page.getByRole('region', { name: 'Plugin in the finished video' });
    await expect(proof).toContainText('Suggested Cinetic');
    await expect(proof).toContainText('Used recording');
    await expect(proof).toContainText(why);
    await expect(page.getByRole('region', { name: 'Cinetic for this part' })).toHaveCount(0);
  });

  test('a viewer on another computer can read the suggestion without making a choice', async ({ page }) => {
    await open(page, { owner: false, plugins: { [key]: suggestion } });
    const card = page.getByRole('region', { name: 'Cinetic for this part' });
    await expect(card).toContainText(suggestion.alternative);
    await expect(card).toContainText('on the computer running Rushes');
    await expect(card.getByRole('button')).toHaveCount(1);
    await expect(card.getByRole('button', { name: /the Cinetic example/ })).toBeVisible();
  });

  test('allowing a plugin in an editable taste is a separate choice after Use', async ({ page }) => {
    const pluginTaste = { allow: [] as string[] };
    await page.route('**/api/takes/sample-take/storyboard/plugin/*', r => r.fulfill({ path: join(dir, 'still.jpg'), contentType: 'image/jpeg' }));
    await page.route('**/api/plugins', r => {
      expect(r.request().postDataJSON()).toEqual({ action: 'allow', id: suggestion.id, profile: 'talking-head' });
      pluginTaste.allow.push(suggestion.id);
      return r.fulfill({ json: { ok: true, data: {} } });
    });
    const s = await open(page, { owner: true, plugins: { [key]: suggestion }, pluginTaste });
    const allow = page.getByRole('button', { name: 'Allow in this taste' });
    const use = page.getByRole('button', { name: 'Use Cinetic' });
    await expect(use).toBeEnabled();
    await expect(allow).toHaveCount(0);
    await use.click();
    await expect(allow).toBeEnabled();
    expect(choice(s)).toEqual({ id: suggestion.id, decision: 'use', fallback: 'stop' });
    expect(pluginTaste.allow).toEqual([]);
    await allow.click();
    await expect(allow).toHaveCount(0);
    expect(pluginTaste.allow).toEqual([suggestion.id]);
    expect(s.posts).toBe(1);
  });
});
