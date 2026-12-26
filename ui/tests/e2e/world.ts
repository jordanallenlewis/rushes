// The states a studio can be in, laid over the mock server for one page: which projects there are, how the last run of
// the sample take ended, whether the server answers. Used by states-true.spec.ts and states-every-page.spec.ts.
import { readFileSync } from 'node:fs';
import type { Page, Route } from '@playwright/test';

export const LONG = 'The countdown the camera watches while everybody waits today'; // 60 letters
const HOME = ['', 'home', 'anna'].join('/'); // a made-up person's folder
export const TRACE = `KeyError: 'Anna at the lake.mp4'
Traceback (most recent call last):
  File "${HOME}/.local/share/uv/tools/rushes/lib/python3.12/site-packages/rushes/pipeline.py", line 1175, in run_stage
    st.fn(ctx)
  File "${HOME}/.local/share/uv/tools/rushes/lib/python3.12/site-packages/rushes/stages/thumbnails.py", line 2411, in run
    rows = [made[name] for name in wanted_names_of_every_picture_that_was_asked_for_by_the_profile_and_the_person]
KeyError: 'Anna at the lake.mp4'
`;
const STAGES = ['ingest', 'analyze', 'transcribe', 'plan', 'cut', 'picture', 'audio', 'captions', 'render', 'qa', 'thumbnails'];
const check = (id: string, sentence: string, more = {}) => ({ id, sentence, time: null, value: 0.4, limit: 0.2, fixable: true, profile_key: null, command: null, ...more });
export const CHECKS = [
  check('bokeh_halo', 'The background blur leaves a bright outline around the person.', { profile_key: 'bokeh.strength' }),
  check('pauses', 'There is a long pause between words at 0:42.', { time: 42, profile_key: 'cut.max_pause' }),
  check('caption_broll_text', 'A caption covers words in the picture at 1:05.', { time: 65 }),
  check('matte_strands', 'Check for stray lines around the person.'), check('loudness', 'The video is louder than the platform wants.'),
  check('broll_no_bars', 'Black bars appear around an extra clip at 2:10.', { time: 130 }),
];

export type End = 'done' | 'checks' | 'checks-no-video' | 'internal' | 'stage' | 'cancelled' | 'board' | 'board-none' | 'signoff' | 'signed' | 'failed-then-held' | 'held-then-failed' | 'undone' | 'running' | 'terminal' | 'model-notice';
type Ev = Record<string, unknown> & { type: string };

/** The events of one run of the sample take that ended (or goes on) like this. */
export function events(end: End): Ev[] {
  const upTo = (last: string) => STAGES.slice(0, STAGES.indexOf(last)).flatMap((stage, index): Ev[] => [{ type: 'start', stage, index, of: STAGES.length }, { type: 'done', stage, cache: 'miss', secs: 3 }]);
  const stop = (stage: string, error: Record<string, unknown>): Ev[] => [...upTo(stage), { type: 'start', stage, index: STAGES.indexOf(stage), of: STAGES.length }, { type: 'error', stage, secs: 1, ...error }, { type: 'run_end', stage: null, ok: false, failed: stage, secs: 40 }];
  const gate = (gate: string, ok: boolean): Ev => ({ type: 'gate', stage: 'qa', gate, ok, warn_only: false });
  const failed: Ev[] = [...upTo('qa'), { type: 'start', stage: 'qa', index: 9, of: 11 }, gate('no_black', true), gate('av_sync', true), ...CHECKS.map((c) => gate(c.id, false)),
    { type: 'error', stage: 'qa', kind: 'gate_failed', title: 'The final check failed', detail: 'The result did not pass a quality check.', message: 'gates failed', fix: '', failed_checks: CHECKS }, { type: 'run_end', stage: null, ok: false, failed: 'qa', secs: 60 }];
  const wait = (stage: string, waits: Record<string, unknown>): Ev[] => [...upTo(stage), { type: 'start', stage, index: STAGES.indexOf(stage), of: STAGES.length }, { type: 'held', stage, secs: 0, ...waits }, { type: 'run_end', stage: null, ok: false, failed: null, secs: 40, ...waits }];
  const held = wait('render', { waits_for: 'signoff', group: 'cut', message: 'review.signoff is on and the final render needs cut, look and package signed', fix: '' });
  // the render is held while the thumbnails, which are made beside it, fail: the run names the one that failed
  const hold = held.find((e) => e.type === 'held')!;
  const broke: Ev = { type: 'error', stage: 'thumbnails', secs: 1, kind: 'internal', title: 'Rushes could not create the thumbnails', detail: 'An unexpected error interrupted the edit.', reportable: true, message: TRACE, fix: '' };
  const both = (...order: Ev[]): Ev[] => [...upTo('render'), { type: 'start', stage: 'render', index: 8, of: 11 }, { type: 'start', stage: 'thumbnails', index: 10, of: 11 }, ...order, { type: 'run_end', stage: null, ok: false, failed: 'thumbnails', secs: 40 }];
  const board = wait('plan', { waits_for: 'storyboard', message: 'The storyboard is waiting for your approval. Nothing heavy starts before that.', fix: 'look at it in the studio' });
  const body: Record<End, Ev[]> = {
    done: [...upTo('qa'), { type: 'start', stage: 'qa', index: 9, of: 11 }, gate('no_black', true), gate('av_sync', true), { type: 'done', stage: 'qa', secs: 2 }, { type: 'start', stage: 'thumbnails', index: 10, of: 11 }, { type: 'done', stage: 'thumbnails', secs: 2 }, { type: 'run_end', stage: null, ok: true, failed: null, secs: 954 }],
    checks: failed, 'checks-no-video': failed,
    internal: stop('thumbnails', { kind: 'internal', title: 'Rushes could not create the thumbnails', detail: 'An unexpected error interrupted the edit.', reportable: true, message: TRACE, fix: 'read the traceback in state.json, then report a bug' }),
    stage: stop('cut', { kind: 'stage_failed', title: 'Rushes could not finish the cut', detail: "A cut at 3:01 would land inside the word 'effectively.'", message: 'EDL rejected by the validator', fix: 'raise cut.pre_roll' }),
    cancelled: stop('picture', { kind: 'interrupted', message: 'interrupted (Ctrl-C)', fix: 're-run; finished stages stay cached' }),
    board, undone: board, // undone: held for a change that was taken back since, beside the video that was approved
    'failed-then-held': both(broke, hold), 'held-then-failed': both(hold, broke),
    'board-none': wait('plan', { waits_for: 'storyboard', message: 'There is no storyboard yet. It comes first, before anything heavy starts.', fix: 'make it in the studio' }),
    signoff: held, signed: held, // held, and signed since: beside the video of an earlier run
    running: [...upTo('picture'), { type: 'start', stage: 'picture', index: 5, of: 11 }, { type: 'progress', stage: 'picture', fraction: 0.4, message: 'grading' }],
    terminal: [], // as running, but nobody in the studio started it
    'model-notice': [...upTo('plan'), { type: 'start', stage: 'plan', index: 3, of: 11 }, { type: 'progress', stage: 'plan', fraction: 0.2 }],
  };
  body.terminal = body.running;
  return [{ type: 'run_start', stage: null, stages: STAGES, take: 'sample-take', profile: 'talking-head', outdir: '.' }, ...body[end]];
}

export interface World {
  /** How the last run of the sample take ended. */
  end?: End;
  /** The name of every project. */
  name?: string;
  /** This many projects in the list, in every state. */
  projects?: number;
  /** The server has storyboards; `made`: this project has one, not approved yet. */
  board?: boolean | 'made';
  /** The project never ran. */
  fresh?: boolean;
  /** Nothing answers, or every answer takes for ever; from the start, or from when `lost.now` is set. */
  answer?: 'never' | 'offline' | 'error';
  /** Set by a test when the server is back: its event streams can be opened again. */
  over?: boolean;
}

const rowOf = (end: End | undefined) => (!end ? {} : {
  status: ({ done: 'done', signed: 'done', undone: 'done', running: 'partial', terminal: 'done', board: 'waiting', 'board-none': 'waiting', signoff: 'waiting' } as Record<string, string>)[end] ?? 'failed',
  master: ['done', 'checks', 'internal', 'signed', 'undone', 'terminal'].includes(end), draft: false, storyboard: end !== 'board-none', interrupted: end === 'cancelled',
  elsewhere: end === 'terminal' || undefined,
  ready: end === 'signed' ? 'signoff' : undefined, waits_for: end.startsWith('board') ? 'storyboard' : end === 'signoff' ? 'signoff' : undefined, checks_failed: end.startsWith('checks') ? CHECKS.length : undefined,
});
const ENDS: End[] = ['done', 'checks', 'internal', 'cancelled', 'board', 'board-none', 'signoff', 'stage'];

/** What the mock server says; null when the page went away meanwhile. */
const answered = async (r: Route) => { try { return await (await r.fetch()).json(); } catch { return null; } };

export async function lay(page: Page, w: World): Promise<void> {
  const envelope = (data: unknown) => ({ rushes_json: 1, command: 'x', ok: true, data, error: null, warnings: [] });
  if (w.answer) {
    const refuse = (r: Route) => (w.answer === 'never' ? undefined : w.answer === 'offline' ? r.abort('connectionrefused') : r.fulfill({ status: 500, contentType: 'application/json', body: 'Internal Server Error' }));
    await page.route(/\/(api|media)\//, refuse);
    await page.routeWebSocket(/\/api\/events\//, (socket) => void (w.over ? socket.connectToServer() : socket.close()));
    return;
  }
  await page.route('**/api/takes', async (r) => {
    if (r.request().method() !== 'GET') return r.fallback();
    const got = await answered(r); if (!got) return;
    const base = got.data.find((t: { take: string }) => t.take === 'sample-take');
    const shape = (t: { take: string; runs: Record<string, unknown>[] }, end: End | undefined, name = w.name) => ({ ...t, runs: t.runs.map((x, i) => ({ ...x, ...(i && end ? {} : rowOf(end)), ...(name ? { name, name_source: 'manual' } : {}) })) });
    // the run that is looked at is the only one of its take: an older one would lead the list
    if (w.end && base) base.runs = base.runs.filter((x: { profile: string }) => x.profile === 'talking-head');
    got.data = got.data.map((t: never) => shape(t, (t as { take: string }).take === 'sample-take' ? w.end : undefined));
    if (w.projects) got.data = Array.from({ length: w.projects }, (_, i) => shape({ ...base, take: i ? `project-${i}` : 'sample-take', runs: base.runs.slice(0, 1).map((x: object) => ({ ...x, updated: 1_790_000_000 - i * 5000 })) }, i ? ENDS[i % ENDS.length] : w.end ?? 'done', w.name ?? `Project ${i}`));
    await r.fulfill({ json: got });
  });
  await page.route('**/api/contract', async (r) => {
    const got = await answered(r); if (!got) return;
    if (w.board) Object.assign(got.data.serve.capabilities, { storyboard: true, storyboard_approval: true });
    await r.fulfill({ json: got });
  });
  if (w.board === 'made') {
    const data = JSON.parse(readFileSync(new URL('../../../tests/data/storyboard-edits.json', import.meta.url), 'utf8'));
    const still = readFileSync(new URL('../../mock/fixtures/root/sample-take/_rushes/talking-head/mock/live/render/0.jpg', import.meta.url));
    const file = (key: string) => ({ key, kind: 'video', duration: 25, width: 640, height: 360, fps: 30, voice: true, light: [true] });
    await page.route('**/api/takes/*/storyboard?**', (r) => r.fulfill({ json: envelope({ state: 'ready', stamp: 'a', making: null, rev: 'aaaaaaaa', newest: 'aaaaaaaa', board: data.board, words: data.words, captions: data.captions, files: { 'harbour.mov': file('h'), 'low-water.mp4': file('l') }, log: { start: {}, operations: [] }, approval: { state: 'none', seen: '00000000', at: null, by: null, changes: [] } }) }));
    await page.route('**/media/sample-take/@light/**', (r) => (r.request().url().includes('.jpg') ? r.fulfill({ body: still, contentType: 'image/jpeg' }) : r.abort()));
  } else if (w.board) {
    await page.route('**/api/takes/*/storyboard?**', (r) => r.fulfill({ json: envelope({ state: 'none', stamp: '', making: null }) }));
    await page.route('**/api/takes/*/storyboard/make', (r) => r.fulfill({ status: 202, json: envelope({ making: { state: 'running', step: 'reading', started: 1, files: [{ name: 'take.mp4', kind: 'video', duration: 25, words: null, pictures: false }], improved: 0, problems: [], error: '' } }) }));
  }
  if (w.fresh) {
    await page.route('**/api/takes', async (r) => {
      const got = await answered(r); if (!got) return;
      for (const t of got.data) Object.assign(t, { runs: [], profiles: [] });
      await r.fulfill({ json: got });
    });
    await page.route('**/api/takes/*/status?**', (r) => r.fulfill({ json: envelope({ schema: 'x', take: 'sample-take', profile: 'talking-head', stages: {} }) }));
    await page.route(/\/api\/takes\/[^/]+\/(outputs|words|edl|peaks|review|qa|signoff)/, (r) => r.fulfill({ status: 404, json: { rushes_json: 1, command: 'x', ok: false, data: null, warnings: [], error: { kind: 'usage', message: 'not there yet', fix: 'run it' } } }));
    await page.routeWebSocket(/\/api\/events\//, (socket) => void socket.close({ code: 4404 }));
  }
  if (!w.end) return;
  const end = w.end;
  await page.routeWebSocket(/\/api\/events\//, (socket) => {
    events(end).forEach((e, seq) => socket.send(JSON.stringify({ schema: 'rushes.event/1', run: 'state-run', seq, t: 1000 + seq, ...e })));
  });
  await page.route('**/api/takes/sample-take/status?**', async (r) => {
    const got = await answered(r); if (!got) return;
    if (got.data?.stages) {
      const last = events(end).filter((e) => e.stage);
      got.data.stages = Object.fromEntries(STAGES.map((n) => {
        const own = last.filter((e) => e.stage === n).map((e) => e.type);
        const err = last.find((e) => e.stage === n && ['error', 'held'].includes(e.type));
        return [n, { status: err ? (end.startsWith('board') || end.startsWith('sign') || end === 'undone' || (end.includes('held') && n === 'render') ? 'held' : 'failed') : own.includes('done') ? 'done' : 'waiting', secs: 3, ...(err ? { kind: err.kind ?? (err.waits_for === 'storyboard' ? 'needs_answer' : 'gate_failed'), error: err.message } : {}) }];
      }));
    }
    await r.fulfill({ json: got });
  });
  if (end === 'signed') {
    await page.route('**/api/takes/sample-take/signoff?**', async (r) => {
      const got = await answered(r); if (!got) return;
      for (const g of got.data.groups) Object.assign(g, { state: 'signed', at: '2026-01-01T00:00:00Z', missing: [], changed: [] });
      await r.fulfill({ json: got });
    });
  }
  const run = { run_id: 'x1', state: 'running', take: 'sample-take', profile: 'talking-head', argv: ['run'], started: Date.now() / 1000 - 90, ended: null, events_run: 'state-run', last_event: null, envelope: null };
  await page.route('**/api/runs', (r) => r.fulfill({ json: envelope(end === 'running' ? [run] : []) }));
  await page.route('**/api/takes/sample-take/run', (r) => r.fulfill({ status: 202, json: envelope({ ...run, events_run: null }) })); // nothing starts on the shared mock
}

/** Two boxes that share more than a pixel. */
export const overlap = (a: { x: number; y: number; width: number; height: number }, b: typeof a): boolean =>
  Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x) > 1 && Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y) > 1;
