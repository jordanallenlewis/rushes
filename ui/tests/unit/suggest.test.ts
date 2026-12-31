import { expect, it, vi } from 'vitest';
import { devicesSince, endedSince, needsAnswer, runNotice } from '../../src/lib/happenings';
import { BEFORE_AN_EDIT, captionPacks, hush, HUSH_S, suggestion } from '../../src/lib/suggest';
import type { Readiness, Run } from '../../src/lib/types';

const part = (id: string, download = true) => ({ id, name: id, licence: 'MIT', size: 100e6, download });
const report = (missing: string[], no: string[] = []): Readiness => ({ tasks: [{ id: 't', name: 't', state: 'missing', missing }], parts: missing.map((m) => part(m, !no.includes(m))) });
const WORDS = BEFORE_AN_EDIT[0];

it('suggests what was missed, with everything its task needs', () => {
  const s = suggestion(report(['mediapipe-face-landmarker', 'mediapipe-selfie-multiclass']), ['mediapipe-face-landmarker'], {}, 0)!;
  expect(s.ids).toHaveLength(2);
  expect(s.detail).toBe('200 MB, free, licence MIT. It stays on this device.');
});
it('suggests nothing that would not work here', () => {
  expect(suggestion(report([WORDS, 'onnxruntime'], ['onnxruntime']), [WORDS], {}, 0)).toBeNull(); // a part this edition has not
  expect(suggestion(report([WORDS], [WORDS]), [WORDS], {}, 0)).toBeNull();
  expect(suggestion({ tasks: [{ id: 't', name: 't', state: 'unavailable', missing: [] }], parts: [] }, [WORDS], {}, 0)).toBeNull(); // this device cannot
  expect(suggestion(report(['somebody-elses']), ['somebody-elses'], {}, 0)).toBeNull(); // nothing to say about it
  expect(suggestion({ ...report([WORDS]), job: { state: 'downloading', done: 1, total: 2 } }, [WORDS], {}, 0)).toBeNull();
});
it('"Not now" holds for a month, for that one only', () => {
  const h = hush({ old: 5 }, [WORDS], 1000);
  expect(h).toEqual({ [WORDS]: 1000 + HUSH_S });
  expect(suggestion(report([WORDS]), [WORDS], h, 2000)).toBeNull();
  expect(suggestion(report([WORDS]), [WORDS], h, 1001 + HUSH_S)).not.toBeNull();
  expect(suggestion(report(['ced-base-onnx']), [WORDS, 'ced-base-onnx'], h, 2000)?.ids).toEqual(['ced-base-onnx']);
});

const run = (id: string, state: Run['state'], more: Partial<Run> = {}): Run => ({ run_id: id, state, take: 'a', profile: 'p', ...more });
it('never asks for approval after an explicit storyboard check fails', () => {
  const data = { failed_checks: [{ id: 'storyboard_match', sentence: 'The title is missing.' }] };
  const error = { kind: 'gate_failed', message: 'The storyboard check failed.', fix: 'Review the edit.' };
  const failed = run('1', 'failed', { envelope: { rushes_json: 1, command: 'run', ok: false, data, error, warnings: [] } });
  expect(needsAnswer(failed)).toBeNull();
  expect(endedSince([run('1', 'running')], [failed])[0].kind).toBe('failed');
});
it('does not call present items missing when a storyboard check fails', () => {
  const data = { storyboard_missing: true };
  const error = { kind: 'gate_failed', message: 'Music plays where you chose silence.', fix: 'You can change the mix.' };
  const failed = run('1', 'failed', { envelope: { rushes_json: 1, command: 'run', ok: false, data, error, warnings: [] } });
  const notice = runNotice({ run: failed, kind: 'failed' }, 'Film', vi.fn());
  expect(notice.text).toBe(error.message);
  expect(notice.title).not.toMatch(/missing/);
});
it('opens the run from a missing picture notice without asking for approval', () => {
  const data = { waits_for: 'storyboard', storyboard_missing: true };
  const error = { kind: 'gate_failed', message: 'Part 2, map.mp4 is missing.', fix: 'Check the file.' };
  const held = run('1', 'waiting', { envelope: { rushes_json: 1, command: 'run', ok: false, data, error, warnings: [] } });
  const open = vi.fn(), notice = runNotice({ run: held, kind: 'answer' }, 'Film', open);
  expect(notice.text).toBe(error.message);
  notice.main!.run();
  expect(open).toHaveBeenCalledWith('run');
});
it('keeps a privacy failure notice free of project titles and technical text', () => {
  const data = { storyboard_missing: true, detail: 'removed words' };
  const error = { kind: 'gate_failed', message: 'Part 2 contains private information.', fix: 'Edit the storyboard.' };
  const failed = run('1', 'failed', { envelope: { rushes_json: 1, command: 'run', ok: false, data, error, warnings: [] } });
  const notice = runNotice({ run: failed, kind: 'failed' }, 'removed words', vi.fn());
  expect(notice.text).toBe(error.message);
  expect(JSON.stringify(notice)).not.toContain('removed words');
});
it('only a run that was going and ended is news, not a cancelled or a draft one', () => {
  const before = [run('1', 'running'), run('2', 'running'), run('3', 'paused'), run('4', 'running', { argv: ['draft'] }), run('5', 'done')];
  const now = [run('1', 'done'), run('2', 'cancelled'), run('3', 'failed'), run('4', 'done', { argv: ['draft'] }), run('5', 'done'), run('6', 'failed')];
  expect(endedSince(before, now).map((n) => [n.run.run_id, n.kind])).toEqual([['1', 'done'], ['3', 'failed']]);
  expect(endedSince([], now)).toEqual([]);
});
it('a run that waits for a sign-off asks, it did not fail', () => {
  const held = run('1', 'failed', { envelope: { error: { kind: 'signoff', message: 'x', fix: '' } } as unknown as Run['envelope'] });
  expect(needsAnswer(held)).toBe('signoff');
  expect(runNotice({ run: held, kind: 'answer' }, 'Film', () => undefined)).toMatchObject({ weight: 'card', title: 'Film waits for you' });
});
it('a device is gone after two looks without it, and back after one with it', () => {
  const at = (state: 'ok' | 'missing' | 'off') => [{ id: 'd', name: 'Desk', state }];
  let d = devicesSince({}, at('ok'));
  d = devicesSince(d.seen, at('missing')); expect(d.went).toEqual([]);
  d = devicesSince(d.seen, at('missing')); expect(d.went).toEqual(['Desk']);
  d = devicesSince(d.seen, at('missing')); expect(d.went).toEqual([]);
  d = devicesSince(d.seen, at('ok')); expect(d.came).toEqual(['Desk']);
  d = devicesSince(d.seen, at('off')); expect(d.went).toEqual([]); // somebody switched it off
});

it('remembers Not now for this project across reloads, without hiding the offer on another', async () => {
  async function open(take: string) {
    vi.resetModules();
    const { app } = await import('../../src/lib/app.svelte');
    const { notices } = await import('../../src/lib/notices.svelte');
    const { forTheNextEdit } = await import('../../src/lib/noticeSources.svelte');
    app.route = { ...app.route, take, profile: 'p' };
    app.caps = { ...app.caps, readiness: true };
    vi.spyOn(app.client, 'readiness').mockResolvedValue(report([WORDS]));
    await forTheNextEdit([]);
    return notices.find('model');
  }
  const card = await open('one');
  expect(card?.later?.label).toBe('Not now');
  card!.later!.run();
  expect(await open('one')).toBeUndefined();
  expect(await open('two')).toBeDefined();
  vi.restoreAllMocks();
});

it('offers only the missing caption pack for the chosen script', () => {
  expect(captionPacks(['zh-Hant', 'zh-TW', 'zh-Hans-TW', 'ja', 'hi-IN', 'es', 'ko', 'ar'])).toEqual(
    ['noto-zh-hant', 'noto-zh-hans', 'noto-ja', 'noto-hi', 'noto-ko', 'noto-ar'],
  );
  const parts = [{ ...part('noto-hi'), licence: 'OFL-1.1', name: 'Hindi captions' }];
  const s = suggestion({ tasks: [], parts }, captionPacks(['hi']), {}, 0);
  expect(s?.title).toBe('Hindi captions');
  expect(s?.detail).toContain('OFL-1.1');
  expect(suggestion({ tasks: [], parts }, captionPacks(['ja']), {}, 0)).toBeNull();
});
