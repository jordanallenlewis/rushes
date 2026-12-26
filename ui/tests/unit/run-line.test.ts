import { describe, expect, it } from 'vitest';
import { emptyRun, reduceAll } from '../../src/lib/runModel';
import { lineOf, type LineInput } from '../../src/lib/runLine';
import { summarize, type NeedsYou, type RunSummary } from '../../src/lib/runState';
import { MARKS, readySays, toCheck, WORDS } from '../../src/lib/standing';

const sum = (more: Partial<RunSummary>): RunSummary => ({ kind: 'done', pill: { label: 'Ready', tone: 'success' }, headline: 'Finished', verdict: null, toCheck: [], warnings: 0, failure: null, finishing: false, needsYou: null, ...more });
const at = (more: Partial<LineInput> = {}): LineInput => ({
  lostFor: null, back: false, waited: null, summary: sum({}), run: emptyRun(), progress: 0.4, time: 'about 1 min left', canPause: true, readOnly: false,
  planning: null, unmade: 0, newVideo: null, pending: 0, remakes: null, behind: null, toCheck: [], onBoard: false, ...more,
});
const says = (i: LineInput) => { const l = lineOf(i); return [l.text, l.more, l.acts.map((a) => a.label).join(' | ')]; };
const running = sum({ kind: 'running', headline: 'Rendering the video' });
const need = (more: Partial<NeedsYou>) => sum({ kind: 'needs-you', needsYou: { title: 'x', covers: '', group: null, next: 'sign', steps: [], ...more } });
const failure = { title: 'Rushes could not finish the cut', why: '', stoppedAt: '', ranSecs: 1, kept: { done: 1, total: 2 }, gates: [], passed: 0, technical: { stage: 'cut', kind: null, gates: [], fix: null, message: '', reportable: false }, remedy: null };

describe('the one line', () => {
  it('says what goes on, with its time and the one thing to do', () => {
    expect(says(at({ summary: sum({ kind: 'starting' }), time: '' }))).toEqual(['Starting…', '', '']);
    expect(says(at({ summary: running }))).toEqual(['Rendering the video', 'about 1 min left', 'Pause']);
    expect(says(at({ summary: running, canPause: false }))[2]).toBe('Cancel');
    expect(lineOf(at({ summary: running })).bar).toBe(0.4);
    const paused = reduceAll([{ type: 'run_start', run: 'r', stages: ['render'], t: 1 }, { type: 'start', stage: 'render', run: 'r', t: 2, index: 0, of: 1 }] as never);
    expect(says(at({ summary: sum({ kind: 'paused' }), run: paused, time: '' }))).toEqual(['Paused at “rendering the video”', '', 'Resume | Cancel']);
  });
  it('asks about each part in plain words, the same on every page', () => {
    expect(says(at({ summary: need({ group: 'look' }) }))).toEqual(['Waiting for you: is the look right?', 'Picture, blur, music.', 'Looks right, continue | Change something']);
    expect(says(at({ summary: need({ group: 'look' }), onBoard: true }))).toEqual(says(at({ summary: need({ group: 'look' }) })));
    expect(says(at({ summary: need({ next: 'build', title: 'All signed' }) }))).toEqual(['Waiting for you: all signed', '', 'Make the video']);
    expect(says(at({ summary: need({ next: 'board', board: 'open' }) }))[2]).toBe('Open the storyboard');
    expect(says(at({ summary: need({ next: 'board', board: 'open' }), onBoard: true }))[2]).toBe(''); // the page has the approval itself
    expect(says(at({ summary: need({ group: 'cut' }), readOnly: true }))[2]).toBe('');
  });
  it('says what became of a change', () => {
    expect(says(at({ pending: 2, remakes: 'Makes 3 steps again.' }))).toEqual(['2 changes not in the video yet', 'Makes 3 steps again.', '']);
    expect(says(at({ newVideo: { run: 'r', changes: 1, before: true } }))).toEqual(['New video ready', '1 change', 'Watch | Compare with before | Close']);
    expect(says(at({ newVideo: { run: 'r', changes: 0, before: false } }))).toEqual(['New video ready', '', 'Watch | Close']);
    expect(says(at({ summary: sum({ kind: 'failed', failure }), unmade: 1 }))).toEqual(['Your change is saved. The video was not made.', 'Rushes could not finish the cut', 'Try again | See why']);
    expect(says(at({ summary: sum({ kind: 'failed', failure }) }))).toEqual(['Rushes could not finish the cut', '', 'Try again | See why']);
    expect(says(at({ behind: 'Makes 2 steps again.' }))).toEqual(['Changed', 'Not in the video yet. Makes 2 steps again.', 'Make the video']);
  });
  it('names what is left to look at, and never a number beside another one', () => {
    expect(says(at({ toCheck: ['shot rhythm'] }))).toEqual(['Ready. 1 thing to check: shot rhythm.', '', 'Look']);
    expect(says(at())).toEqual(['Ready', '', '']);
    expect(toCheck(['a', 'b', 'c', 'd'])).toBe('4 things to check: a, b and 2 more');
    expect(readySays(['a', 'b'])).toBe('Ready. 2 things to check: a and b');
  });
  it('puts a server that is gone before everything, first quietly, and after a while with a question', () => {
    expect(lineOf(at({ summary: running, lostFor: 1 })).id).toBe('running'); // one lost request is no news
    const lost = lineOf(at({ summary: running, lostFor: 2 }));
    expect([lost.text, lost.acts, lost.bar]).toEqual(['Connection to Rushes lost. Trying again…', [], 0.4]);
    expect(says(at({ summary: running, lostFor: 15 }))[0]).toContain('Is Rushes still running?');
    expect(says(at({ summary: running, lostFor: 15 }))[2]).toBe('Try again');
    expect(says(at({ back: true }))[0]).toBe('Connected again');
    // started again with another key: this page cannot go on, and must not go on saying that a run is going
    expect(says(at({ summary: running, refuses: 'link' }))).toEqual(['This address is no longer valid.', 'Open Rushes again from the app, or with the address it printed. What you did is kept in this browser.', '']);
    expect(says(at({ summary: running, refuses: 'error' }))[0]).toBe('Rushes had a problem. Trying again…');
  });
  it('claims nothing while nothing is known', () => {
    const loading = sum({ kind: 'loading' });
    expect(says(at({ summary: loading, waited: 1 }))).toEqual(['', '', '']);
    expect(says(at({ summary: loading, waited: 5 }))[0]).toBe('Still loading…');
    expect(says(at({ summary: loading, waited: 15 }))).toEqual(['Rushes does not answer.', 'What you did is kept in this browser.', 'Try again']);
  });

  it('does not blame the server when only the events of the run are stopped on the way', () => {
    const [loading, starting] = [sum({ kind: 'loading' }), sum({ kind: 'starting' })];
    expect(says(at({ summary: loading, waited: 20, mute: true }))[0]).toBe('The progress does not get through.');
    expect(says(at({ summary: starting, mute: true })).slice(0, 2)).toEqual(['The progress does not get through.', 'The video is being made all the same.']);
  });
});

it('has one word for each state, and no two marks alike for what asks for something different', () => {
  expect(new Set(Object.values(WORDS)).size).toBe(Object.keys(WORDS).length);
  expect(new Set([MARKS.ready, MARKS.waiting, MARKS.stopped, MARKS.new]).size).toBe(4);
});
it('a finished run names the checks that only warned, from the list or else from its events', () => {
  const run = reduceAll([{ type: 'run_start', run: 'r', stages: ['qa'], t: 1 }, { type: 'gate', stage: 'qa', gate: 'shot_rhythm', ok: false, warn_only: true, run: 'r', t: 2 }, { type: 'gate', stage: 'qa', gate: 'no_black', ok: true, warn_only: false, run: 'r', t: 2 }, { type: 'done', stage: 'qa', secs: 1, run: 'r', t: 3 }, { type: 'run_end', ok: true, failed: null, secs: 60, run: 'r', t: 4 }] as never);
  const base = { r: run, active: false, paused: false, lastSecs: {}, now: 5, signoff: null, stopped: null, videoSecs: 29 };
  expect(summarize(base)).toMatchObject({ toCheck: ['shot rhythm'], pill: { label: 'Ready · 1 thing to check: shot rhythm' }, headline: 'Finished in 1:00 · 29 s video · 1 thing to check: shot rhythm' });
  expect(summarize({ ...base, warned: ['pauses'] }).toCheck).toEqual(['long pauses']);
  expect(summarize({ ...base, warned: [] }).pill.label).toBe('Ready · checks passed');
});

it('keeps the final check verdict even when an earlier run failed to start', () => {
  const verdict = { text: 'The video is made, but 1 check failed', short: '1 check failed' };
  const summary = sum({ kind: 'failed', failure: { ...failure, title: verdict.text, verdict }, verdict });
  expect(says(at({ summary, unmade: 1 }))[0]).toBe(verdict.text);
});
