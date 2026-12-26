import { expect, it } from 'vitest';
import { devicesSince, endKind, endedSince, needsAnswer, runNotice, whyEnded } from '../../src/lib/happenings';
import { BEFORE_AN_EDIT, hush, HUSH_S, suggestion } from '../../src/lib/suggest';
import type { Readiness, Run } from '../../src/lib/types';

const part = (id: string, download = true) => ({ id, name: id, licence: 'MIT', size: 100e6, download });
const report = (missing: string[], no: string[] = []): Readiness => ({ tasks: [{ id: 't', name: 't', state: 'missing', missing }], parts: missing.map((m) => part(m, !no.includes(m))) });
const WORDS = BEFORE_AN_EDIT[0];

it('suggests what was missed, with everything its task needs', () => {
  const s = suggestion(report(['mediapipe-face-landmarker', 'mediapipe-selfie-multiclass']), ['mediapipe-face-landmarker'], {}, 0)!;
  expect(s.ids).toHaveLength(2);
  expect(s.line).toBe('Skin smoothing can follow your face.');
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
const ended = (state: Run['state'], error: Record<string, unknown> | null, data: unknown = null, more: Partial<Run> = {}) => run('1', state, { envelope: { error, data } as unknown as Run['envelope'], ...more });
it('a run that waits for the storyboard asks for it, in the state and in the words', () => {
  const open: string[] = [];
  for (const [message, text] of [['The storyboard is waiting for your approval.', /^Look at the storyboard and approve it/], ['There is no storyboard yet.', /^It has no storyboard yet\. Make one/]] as const) {
    const waits = ended('waiting', { kind: 'needs_answer', message, fix: '' });
    const [news] = endedSince([run('1', 'running')], [waits]);
    expect(news.kind).toBe('answer');
    const card = runNotice(news, 'Film', (view) => open.push(view));
    expect(card).toMatchObject({ weight: 'card', title: 'Film waits for you', main: { label: 'Open the storyboard' } });
    expect(card.text).toMatch(text);
    expect(card.tone).not.toBe('error');
    card.main!.run();
  }
  expect(open).toEqual(['storyboard', 'storyboard']);
  // nothing but the exit code came through
  expect(needsAnswer(run('1', 'waiting', { exit_code: 6, envelope: null }))).toBe('storyboard');
});
it('a failed final check says the same sentence in a notice', () => {
  const failed = ended('failed', { kind: 'gate_failed', stage: 'qa', message: 'x', fix: '' }, { failed_checks: [{}, {}], master: '/x/master.mp4' });
  expect(runNotice({ run: failed, kind: 'failed' }, 'Film', () => undefined)).toMatchObject({ title: 'Film', text: 'The video is made, but 2 checks failed. The project says what they found.', main: { label: 'See the checks' } });
  expect(endKind(failed).checks?.short).toBe('2 checks failed');
});
it('checks of a step before the video say nothing about a video: the one there is an older one', () => {
  const sound = ended('failed', { kind: 'gate_failed', stage: 'audio', message: 'the sound is flat', fix: '' }, { failed_checks: [{}], stages: { audio: 'failed' }, master: '/x/master.mp4' });
  expect(endKind(sound)).toEqual({ waits: null, checks: null });
  expect(runNotice({ run: sound, kind: 'failed' }, 'Film', () => undefined)).toMatchObject({ title: 'Film stopped', main: { label: 'See why' } });
});
it('a step that failed waits for nobody, whatever its message is about', () => {
  for (const [stage, message] of [['qa', 'QA failed storyboard_match: part 2 is not in the video'], ['qa', 'QA failed: ask for a sign-off'], ['cut', 'the storyboard asks for a part that is gone']]) {
    const failed = ended('failed', { kind: 'gate_failed', stage, message, fix: '' }, { failed_checks: stage === 'qa' ? [{ id: 'storyboard_match' }] : undefined, stages: { [stage]: 'failed' }, master: '/x/master.mp4' });
    expect(needsAnswer(failed), message).toBeNull();
    const [news] = endedSince([run('1', 'running')], [failed]);
    expect(news.kind).toBe('failed');
    expect(runNotice(news, 'Film', () => undefined).text).not.toMatch(/approve|sign/);
    expect(endKind(failed).checks?.short).toBe(stage === 'qa' ? '1 check failed' : undefined);
  }
  // the final check alone, asked for before the storyboard was approved: that one waits
  expect(needsAnswer(ended('waiting', { kind: 'needs_answer', stage: 'qa', message: 'x', fix: '' }, { stages: { qa: 'held' } }))).toBe('storyboard');
  expect(needsAnswer(ended('waiting', { kind: 'gate_failed', stage: 'render', message: 'review.signoff is on', fix: '' }, { stages: { render: 'held' } }))).toBe('signoff');
});
it('a page beside the run never prints what a program said to itself', () => {
  expect(whyEnded(ended('failed', { kind: 'internal', message: 'KeyError: x\nTraceback (most recent call last):\n  File "/x/site-packages/a.py"', fix: '' }))).toBe('Something in Rushes went wrong. Try again; if it happens again, restart Rushes.');
  expect(whyEnded(ended('failed', { kind: 'stage_failed', message: 'cut failed: no words were heard\nmore', fix: '' }))).toBe('cut failed: no words were heard');
  expect(whyEnded(ended('waiting', { kind: 'needs_answer', message: 'x', fix: '' }))).toMatch(/waits for its storyboard/);
  expect(whyEnded(ended('failed', null))).toMatch(/^Something in Rushes went wrong/);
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
