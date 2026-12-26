import { describe, expect, it } from 'vitest';
import safeSetKeys from '../../mock/safe-set-keys.json';
import { emptyRun, reduceAll } from '../../src/lib/runModel';
import type { RunView } from '../../src/lib/runModel';
import {
  PHASES,
  offerAnswer,
  type RunSummary,
  computeLine,
  computeRows,
  costLine,
  currentPhase,
  failureMeta,
  phaseOf,
  phases,
  remedyFor,
  summarize,
} from '../../src/lib/runState';
import type { SignoffStatus } from '../../src/lib/types';

let seq = 0;
const event = (type: string, stage: string | null, extra: Record<string, unknown> = {}) => ({
  schema: 'rushes.event/1', seq: seq++, t: 1000 + seq, run: 'r1', type, stage, ...extra,
});
const start = (stages: string[], deps?: Record<string, string[]>) => event('run_start', null, {
  stages, deps, mode: deps ? 'dag' : 'serial', take: 'take', outdir: 'out', profile: 'talking-head',
});
const begin = (stage: string, index = 0, of = 1) => event('start', stage, { layer: 'picture', index, of });
const done = (stage: string, secs = 1) => event('done', stage, { secs, cache: 'miss' });
const end = (ok: boolean, failed: string | null = null, extra: Record<string, unknown> = {}) => event('run_end', null, { ok, failed, ...extra });
const fold = (events: unknown[]): RunView => reduceAll(events as never);

const baseInput = (r: RunView) => ({
  r, active: false, paused: false, lastSecs: {}, now: r.lastT ?? 1000,
  signoff: null, stopped: null, videoSecs: null,
});

const signoff = (states: ('signed' | 'unsigned' | 'stale')[]): SignoffStatus => ({
  path: 'signoff.json', enforced: true, signed: null,
  groups: (['cut', 'look', 'package'] as const).map((group, index) => ({
    group, stages: [], missing: [], state: states[index], changed: [], drafts_changed: [], at: null,
    note: '', sample: '', can_sign: index === states.findIndex((state) => state !== 'signed'),
  })),
});

describe('run phases', () => {
  it('counts all 28 stages and omits empty phases in a partial run', () => {
    seq = 0;
    const order = PHASES.flatMap((phase) => phase.stages);
    const full = phases(fold([start(order), ...order.flatMap((stage, index) => [begin(stage, index, order.length), done(stage)])]));
    expect(full.map((phase) => [phase.name, phase.total, phase.done, phase.state])).toEqual([
      ['Watching the footage', 3, 3, 'done'], ['Choosing the moments', 4, 4, 'done'],
      ['Picture and sound', 16, 16, 'done'], ['Putting it together', 4, 4, 'done'], ['Final check', 1, 1, 'done'],
    ]);
    const partial = phases(fold([start(['matte', 'skin']), begin('matte', 0, 2), done('matte')]));
    expect(partial).toHaveLength(1);
    expect(partial[0]).toMatchObject({ id: 'look', total: 2, done: 1, state: 'running' });
    expect(currentPhase(partial)?.id).toBe('look');
  });

  it('puts an unknown stage with the nearest known stage before it', () => {
    const order = ['matte', 'plugin-pass', 'render'];
    expect(phaseOf('plugin-pass', order)).toBe('look');
    expect(phaseOf('first-plugin', ['first-plugin', 'render'])).toBe('cut');
    expect(phases(fold([start(order)])).map((phase) => [phase.id, phase.total])).toEqual([['look', 2], ['package', 1]]);
  });
});

describe('run summaries', () => {
  it('covers every run kind and exact pill copy', () => {
    seq = 0;
    const idle = emptyRun();
    const running = fold([start(['skin']), begin('skin'), event('progress', 'skin', { piece: 3, pieces: 13, eta_s: 90 })]);
    const finished = fold([start(['qa']), begin('qa'), event('gate', 'qa', { gate: 'all_good', ok: true, warn_only: false }), done('qa'), end(true, null, { secs: 954 })]);
    const errored = fold([start(['matte']), begin('matte'), event('error', 'matte', { kind: 'tool', message: 'Worker stopped', fix: 'retry' }), end(false, 'matte', { secs: 20 })]);
    const stopped = summarize({ ...baseInput(running), stopped: { stage: 'matte', done: 12 } });
    const rows = [
      summarize(baseInput(idle)),
      summarize({ ...baseInput(idle), active: true }),
      summarize({ ...baseInput(running), active: true }),
      summarize({ ...baseInput(running), active: true, paused: true }),
      summarize({ ...baseInput(running), active: true, signoff: signoff(['unsigned']) }),
      summarize(baseInput(errored)),
      stopped,
      summarize({ ...baseInput(finished), videoSecs: 56 }),
    ];
    expect(rows.map((row) => row.kind)).toEqual(['idle', 'starting', 'running', 'paused', 'running', 'failed', 'stopped', 'done']);
    expect(rows.map((row) => row.pill.label)).toEqual(['Not started', 'Running', 'Running', 'Paused', 'Running', 'Failed', 'Stopped', 'Done · checks passed']);
    expect(rows[3].headline).toBe('Paused · Evening the skin, piece 4 of 13');
    expect(rows[6].headline).toBe('Stopped · Separating you from the background');
    expect(rows[7].headline).toBe('Finished in 15:54 · 56 s video · 1 of 1 checks passed');
  });

  it('surfaces a failed gate immediately while the remaining run finishes', () => {
    seq = 0;
    const message = "QA: The blur's edge band around the person is too wide or too narrow in places. (gates failed: bokeh_band_range; details: out/qa.json)";
    const r = fold([
      start(['qa', 'thumbnails']), begin('qa', 0, 2), event('gate', 'qa', { gate: 'bokeh_band_range', ok: false, warn_only: false }),
      event('error', 'qa', { kind: 'quality', message, fix: 'lower strength' }), begin('thumbnails', 1, 2),
    ]);
    const summary = summarize({ ...baseInput(r), active: true });
    expect(summary.kind).toBe('failed');
    expect(summary.pill.label).toBe('1 check failed');
    expect(summary.finishing).toBe(true);
    expect(summary.failure?.title).toBe('1 check failed');
    expect(summary.failure?.why).toContain('blur edge width');
    expect(summary.failure?.technical.message).toBe(message);
    expect(summary.failure?.remedy?.primary.label).toBe('Re-run with softer blur');
  });

  it('uses only structured explanations and gives older events a short fallback', () => {
    const error = { kind: 'stage_failed', message: 'EDL rejected by the validator', fix: 'original command' };
    const old = fold([start(['cut']), begin('cut'), event('error', 'cut', error), end(false, 'cut')]);
    const previous = summarize(baseInput(old));
    expect(previous.headline).toBe('Rushes could not finish the cut');
    expect(previous.failure?.why).not.toContain(error.message);
    expect(previous.failure?.technical).toMatchObject(error);
    expect(previous.failure?.remedy?.primary.label).toBe('Try again');
    const fields = { ...error, title: 'The cut stopped', detail: 'A word would be split at 3:01.', reportable: true };
    for (const run of [
      fold([start(['cut']), begin('cut'), event('error', 'cut', fields), end(false, 'cut')]),
      fold([start(['cut']), end(false, 'cut', fields)]),
    ]) {
      const summary = summarize(baseInput(run));
      expect(summary.headline).toBe(fields.title);
      expect(summary.failure?.why).toBe(fields.detail);
      expect(summary.failure?.technical.reportable).toBe(true);
    }
  });

  it('a run that waits for the storyboard is no failure, and offers to make or to open it', () => {
    const waits = (kind: string, title: string, message: string) => {
      seq = 0;
      return fold([start(['ingest', 'plan', 'cut']), begin('ingest'), done('ingest'), begin('plan'), event('error', 'plan', { kind, title, message, fix: 'look at it' }), end(false, 'plan')]);
    };
    const approval = 'The storyboard is waiting for your approval. Nothing heavy starts before that.';
    const none = 'There is no storyboard yet. It comes first, before anything heavy starts.';
    // the kind of this version, and how versions before it said the same
    for (const [kind, title] of [['needs_answer', 'Waiting for your storyboard'], ['gate_failed', 'The storyboard comes first']]) {
      const open = summarize(baseInput(waits(kind, title, approval)));
      expect(open).toMatchObject({ kind: 'needs-you', failure: null, verdict: null, headline: 'Waiting for your storyboard', pill: { label: 'Waiting for you', tone: 'info' }, needsYou: { group: null, board: 'open', covers: approval } });
      expect(summarize(baseInput(waits(kind, title, none))).needsYou?.board).toBe('make');
      expect(summarize({ ...baseInput(waits(kind, title, none)), hasBoard: true }).needsYou?.board).toBe('open'); // made since
      expect(phases(waits(kind, title, approval)).map((p) => p.state)).not.toContain('failed');
    }
    // any other failed check stays a failure
    expect(summarize(baseInput(waits('gate_failed', 'The plan failed', 'x'))).kind).toBe('failed');
  });

  it('asks for the storyboard first when it changed while the video waited for a sign-off', () => {
    seq = 0;
    const r = fold([start(['render']), begin('render'), event('held', 'render', { waits_for: 'signoff', group: 'cut', message: 'review.signoff is on', fix: '' }), end(false, null, { waits_for: 'signoff', group: 'cut' })]);
    const signed = signoff(['signed', 'signed', 'signed']);
    expect(summarize({ ...baseInput(r), signoff: signed, waitsFor: 'storyboard', hasBoard: true })).toMatchObject({ headline: 'Waiting for your storyboard', needsYou: { next: 'board', board: 'open' } });
    expect(summarize({ ...baseInput(r), signoff: signed, waitsFor: 'signoff', hasBoard: true }).headline).toBe('All signed');
  });

  it('names the step that failed in an old log, where the hold beside it was written as an error too', () => {
    // versions before this one said a hold as an error of the step; the render comes before the thumbnails in every run
    const old = (hold: Record<string, unknown>) => {
      seq = 0;
      return fold([start(['render', 'thumbnails'], {}), begin('render'), event('error', 'render', { fix: '', ...hold }), begin('thumbnails'), event('error', 'thumbnails', { kind: 'stage_failed', title: 'Rushes could not create the thumbnails', message: 'no picture could be made', fix: '' }), end(false, 'thumbnails')]);
    };
    for (const hold of [{ kind: 'gate_failed', message: 'review.signoff is on and the final render needs cut signed' }, { kind: 'gate_failed', title: 'The storyboard comes first', message: 'x' }]) {
      const got = summarize(baseInput(old(hold)));
      expect(got).toMatchObject({ kind: 'failed', needsYou: null, headline: 'Rushes could not create the thumbnails' });
      expect(got.failure?.technical.stage).toBe('thumbnails');
    }
  });

  it('claims nothing before the server has said how the project stands', () => {
    expect(summarize({ ...baseInput(emptyRun()), heard: false })).toMatchObject({ kind: 'loading', headline: 'Loading the project', pill: { label: 'Loading' } });
    expect(summarize({ ...baseInput(emptyRun()), heard: true }).headline).toBe('Not started');
  });

  it('how the last run ended is no news of the one that has just started', () => {
    seq = 0;
    const last = fold([start(['render']), begin('render'), event('error', 'render', { kind: 'stage_failed', message: 'x', fix: '' }), end(false, 'render')]);
    const input = { ...baseInput(last), active: true };
    expect(summarize({ ...input, activeRun: null })).toMatchObject({ kind: 'starting', failure: null, headline: 'Starting the run' });
    expect(summarize({ ...input, activeRun: 'r2' }).kind).toBe('starting');
    expect(summarize({ ...input, activeRun: 'r1' }).kind).toBe('failed'); // its own end, before its process is gone
    expect(summarize(input).kind).toBe('failed'); // a draft, which has no events here
  });

  // #988: the headline, the panel and the status bar say one sentence
  it('says one thing about the final check: all passed, some failed with and without a video, stopped', () => {
    const checked = (failed: number, passed: number) => {
      seq = 0;
      const gates = [...Array(failed).keys()].map((n) => event('gate', 'qa', { gate: `bad_${n}`, ok: false, warn_only: false }));
      const good = [...Array(passed).keys()].map((n) => event('gate', 'qa', { gate: `good_${n}`, ok: true, warn_only: false }));
      const last = failed ? [event('error', 'qa', { kind: 'gate_failed', message: 'x', fix: '' }), end(false, 'qa')] : [done('qa'), end(true, null, { secs: 60 })];
      return fold([start(['qa']), begin('qa'), ...gates, ...good, ...last]);
    };
    const all = summarize({ ...baseInput(checked(0, 5)), master: true });
    expect([all.kind, all.verdict?.text, all.headline, all.pill.label]).toEqual(['done', '5 of 5 checks passed', 'Finished in 1:00 · 5 of 5 checks passed', 'Done · checks passed']);
    const some = summarize({ ...baseInput(checked(6, 2)), master: true });
    expect([some.headline, some.verdict?.text, some.failure?.verdict?.text]).toEqual(Array(3).fill('The video is made, but 6 checks failed'));
    expect(some.pill.label).toBe('6 checks failed');
    expect(summarize({ ...baseInput(checked(1, 2)), master: true }).headline).toBe('The video is made, but 1 check failed');
    const none = summarize({ ...baseInput(checked(6, 2)), master: false });
    expect([none.headline, none.verdict?.text]).toEqual(Array(2).fill('6 checks failed and there is no video to watch'));
    const running = fold([start(['qa']), begin('qa')]);
    const stopped = summarize({ ...baseInput(running), stopped: { stage: 'qa', done: 3 }, master: true });
    expect([stopped.kind, stopped.verdict, stopped.pill.label]).toEqual(['stopped', null, 'Stopped']);
    expect(stopped.headline).toMatch(/^Stopped · /);
    seq = 0; // a finished run without a check claims none
    expect(summarize(baseInput(fold([start(['cut']), begin('cut'), done('cut'), end(true, null, { secs: 60 })]))).pill.label).toBe('Done');
  });

  it('says nothing of the video while it is not known whether there is one', () => {
    seq = 0;
    const r = fold([start(['render', 'qa']), begin('render'), done('render'), begin('qa'), event('gate', 'qa', { gate: 'a', ok: false, warn_only: false }), event('error', 'qa', { kind: 'gate_failed', message: 'x', fix: '' }), end(false, 'qa')]);
    expect(summarize(baseInput(r)).headline).toBe('1 check failed'); // the project list has not come yet
    expect(summarize({ ...baseInput(r), master: false }).headline).toBe('1 check failed'); // it is from before this run made the video
    expect(summarize({ ...baseInput(r), master: true }).headline).toBe('The video is made, but 1 check failed');
  });

  it('what a person did since the run stopped for the storyboard counts', () => {
    seq = 0;
    const none = fold([start(['plan']), begin('plan'), event('error', 'plan', { kind: 'needs_answer', message: 'There is no storyboard yet. It comes first, before anything heavy starts.', fix: '' }), end(false, 'plan')]);
    expect(summarize({ ...baseInput(none), hasBoard: true }).needsYou).toMatchObject({ board: 'open', covers: 'The storyboard is waiting for your approval. Nothing heavy starts before that.' });
    expect(summarize({ ...baseInput(none), hasBoard: true, ready: 'storyboard' })).toMatchObject({ headline: 'The storyboard is approved', needsYou: { next: 'build', covers: 'The video can be made now.' } });
  });

  it('an internal error says what to do, never what the program said', () => {
    seq = 0;
    const message = 'KeyError: \'x\'\nTraceback (most recent call last):\n  File "/opt/x/site-packages/rushes/stages/thumbnails.py", line 3, in run';
    const r = fold([start(['thumbnails']), begin('thumbnails'), event('error', 'thumbnails', { kind: 'internal', message, fix: 'read the traceback in state.json, then report a bug', title: 'Rushes could not create the thumbnails', detail: 'An unexpected error interrupted the edit.', reportable: true }), end(false, 'thumbnails')]);
    const got = summarize(baseInput(r));
    expect(got.headline).toBe('Rushes could not create the thumbnails');
    expect(got.failure?.why).toBe('Something in Rushes went wrong here. Try this step again. If it stops again, copy the report and open an issue.');
    expect(got.failure?.remedy?.primary).toMatchObject({ label: 'Try again', from: 'thumbnails' });
    // recorded by a version that sent no title
    seq = 0;
    const old = summarize(baseInput(fold([start(['thumbnails']), begin('thumbnails'), event('error', 'thumbnails', { kind: 'internal', message, fix: '' }), end(false, 'thumbnails')])));
    expect(`${old.headline} ${old.failure?.why}`).not.toMatch(/Traceback|KeyError|site-packages/);
  });

  it('recognises a sign-off hold, including signed/current/next and stale steps', () => {
    seq = 0;
    const held = fold([start(['render']), begin('render'), event('error', 'render', { kind: 'signoff', message: 'Sign-off required', fix: 'sign' }), end(false, 'render')]);
    const needed = summarize({ ...baseInput(held), signoff: signoff(['signed', 'unsigned', 'unsigned']) });
    expect(needed.kind).toBe('needs-you');
    expect(needed.needsYou).toMatchObject({ title: 'Waiting for you to sign off the look', group: 'look' });
    expect(needed.needsYou?.steps.map((step) => step.state)).toEqual(['signed', 'current', 'next']);
    const stale = summarize({ ...baseInput(held), signoff: signoff(['stale', 'unsigned', 'unsigned']) });
    expect(stale.needsYou?.steps[0].state).toBe('stale');
  });

  it('a build that waits for a sign-off is no failure, also once everything is signed (#1076)', () => {
    seq = 0;
    const said = { waits_for: 'signoff', group: 'look', message: 'look (not signed)', fix: 'sign off the look' };
    const held = fold([start(['captions', 'render']), begin('render'), event('held', 'render', { ...said, secs: 0 }), end(false, null, said)]);
    expect(held.stages.render).toMatchObject({ status: 'waiting', error: null });
    const input = { ...baseInput(held), signoff: signoff(['signed', 'unsigned', 'unsigned']) };
    expect(summarize(input)).toMatchObject({ kind: 'needs-you', failure: null, headline: 'Waiting for you to sign off the look', needsYou: { group: 'look', next: 'sign' } });
    expect(summarize({ ...input, signoff: null }).needsYou).toMatchObject({ group: 'look', next: 'sign' });
    const all = { ...input, signoff: signoff(['signed', 'signed', 'signed']) };
    expect(summarize(all)).toMatchObject({ kind: 'needs-you', failure: null, headline: 'All signed', needsYou: { next: 'build' } });
    expect(summarize({ ...all, starting: true })).toMatchObject({ kind: 'starting', failure: null, needsYou: null, headline: 'Starting the run' });
  });

  it('what a change makes again comes before the sign-off that covers it', () => {
    seq = 0;
    const said = { waits_for: 'signoff', group: 'package', message: '', fix: '' };
    const held = fold([start(['render']), begin('render'), event('held', 'render', { ...said, secs: 0 }), end(false, null, said)]);
    const status = signoff(['signed', 'signed', 'unsigned']);
    status.groups[2].waiting = ['captions'];
    expect(summarize({ ...baseInput(held), signoff: status })).toMatchObject({ kind: 'needs-you', headline: 'Your changes come first', needsYou: { group: null, next: 'build' } });
    const signed = signoff(['signed', 'signed', 'signed']); // a change that came after the last sign-off
    signed.groups[1].waiting = ['audio'];
    expect(summarize({ ...baseInput(held), signoff: signed })).toMatchObject({ kind: 'needs-you', headline: 'Your changes come first', needsYou: { group: null, next: 'build', covers: 'Rushes makes them, then you sign off the look.' } });
    status.groups[2].waiting = [];
    expect(summarize({ ...baseInput(held), signoff: status }).needsYou).toMatchObject({ group: 'package', next: 'sign' });
  });

  it('a failure in this run outranks an older interruption, and a sign-off waits for the person before its status has come', () => {
    seq = 0;
    const failed = fold([start(['qa']), begin('qa'), event('gate', 'qa', { gate: 'bokeh_halo_p90', ok: false, warn_only: false }), event('error', 'qa', { kind: 'quality', message: 'QA: The halo is too strong.', fix: 'lower' }), end(false, 'qa')]);
    const s1 = summarize({ ...baseInput(failed), stopped: { stage: 'matte', done: 9 } });
    expect(s1.kind).toBe('failed');
    expect(s1.failure?.remedy?.primary.label).toBe('Re-run with softer blur');
    seq = 0;
    const held = fold([start(['render']), begin('render'), event('error', 'render', { kind: 'signoff', message: 'Sign-off required', fix: 'sign' }), end(false, 'render')]);
    // which part comes next has not come yet, or cannot be read: it waits all the same, as the project list says
    expect(summarize({ ...baseInput(held), signoff: null })).toMatchObject({ kind: 'needs-you', headline: 'Waiting for your sign-off', failure: null });
  });

  // the run names the step it ended at: one that failed wins over one that waits (tests/test_failed_or_waits.py)
  describe('a step that failed beside a render that is held for a sign-off', () => {
    const said = { waits_for: 'signoff', group: 'cut', message: 'review.signoff is on and the final render needs cut, look and package signed for the current stage keys: cut (not signed)', fix: '' };
    const hold = () => event('held', 'render', said);
    const broke = (kind = 'internal') => event('error', 'thumbnails', { kind, title: 'Rushes could not create the thumbnails', message: 'KeyError: x', fix: '' });
    const both = (events: () => unknown[], ...last: unknown[]) => { seq = 0; return fold([start(['cut', 'render', 'thumbnails']), begin('cut'), done('cut'), begin('render', 1), begin('thumbnails', 2), ...events(), ...last]); };
    const unsigned = signoff(['unsigned', 'unsigned', 'unsigned']);
    it.each([['first', () => [broke(), hold()]], ['last', () => [hold(), broke()]]])('is what the page tells, also when it came %s', (_, events) => {
      const got = summarize({ ...baseInput(both(events, end(false, 'thumbnails'))), signoff: unsigned, renderHeld: true });
      expect(got).toMatchObject({ kind: 'failed', pill: { label: 'Failed' }, headline: 'Rushes could not create the thumbnails', needsYou: null });
      expect(got.failure?.technical.stage).toBe('thumbnails');
      expect(got.failure?.remedy?.primary).toMatchObject({ label: 'Try again', from: 'thumbnails' });
      expect(JSON.stringify(got)).not.toMatch(/sign-off|review\.signoff/);
      const parts = phases(both(events, end(false, 'thumbnails'))).flatMap((p) => p.segments);
      expect(parts.map((x) => [x.stage, x.status])).toEqual([['cut', 'done'], ['render', 'waiting'], ['thumbnails', 'failed']]);
      expect(computeRows(both(events, end(false, 'thumbnails')), {}).map((x) => [x.stage, x.timing])).toEqual([['render', 'not started'], ['thumbnails', 'failed']]);
    });
    it('waits for the person when nothing failed, and is no failure while the rest still runs', () => {
      expect(summarize({ ...baseInput(both(() => [hold()], done('thumbnails'), end(false, null, said))), signoff: unsigned })).toMatchObject({ kind: 'needs-you', failure: null, headline: 'Waiting for you to sign off the cut' });
      expect(summarize({ ...baseInput(both(() => [hold()])), active: true, signoff: unsigned })).toMatchObject({ kind: 'running', failure: null, pill: { label: 'Running' } });
      expect(summarize({ ...baseInput(both(() => [hold(), broke()])), active: true, signoff: unsigned })).toMatchObject({ kind: 'failed', finishing: true, headline: 'Rushes could not create the thumbnails' });
    });
    it('is a stop when the run was stopped meanwhile', () => {
      const r = both(() => [hold(), broke('interrupted')], end(false, 'thumbnails'));
      expect(summarize({ ...baseInput(r), signoff: unsigned, renderHeld: true, stopped: { stage: 'thumbnails', done: 1 } })).toMatchObject({ kind: 'stopped', needsYou: null });
    });
    it('goes back to the wait once the step was made again on its own', () => {
      seq = 0;
      const again = fold([start(['thumbnails']), begin('thumbnails'), done('thumbnails'), end(true, null, { secs: 9 })]);
      expect(summarize({ ...baseInput(again), signoff: unsigned, waitsFor: 'signoff' })).toMatchObject({ kind: 'needs-you', headline: 'Waiting for you to sign off the cut' });
      expect(summarize({ ...baseInput(again), signoff: unsigned, ready: 'signoff' })).toMatchObject({ kind: 'needs-you', headline: 'All signed' });
      expect(summarize({ ...baseInput(again), signoff: unsigned }).kind).toBe('done');
      // the list can be a moment behind: a run that made the video itself is done
      seq = 0;
      const whole = fold([start(['render']), begin('render'), done('render'), end(true, null, { secs: 9 })]);
      expect(summarize({ ...baseInput(whole), signoff: unsigned, waitsFor: 'signoff' }).kind).toBe('done');
    });
  });

  it('some steps that were made on their own do not finish what the storyboard asks for', () => {
    seq = 0;
    const some = { ...baseInput(fold([start(['render']), begin('render'), done('render'), end(true, null, { secs: 12 })])), hasBoard: true };
    expect(summarize({ ...some, ready: 'storyboard' })).toMatchObject({ kind: 'needs-you', headline: 'The storyboard is approved', needsYou: { next: 'build' } });
    expect(summarize({ ...some, waitsFor: 'storyboard' })).toMatchObject({ kind: 'needs-you', headline: 'Waiting for your storyboard', needsYou: { board: 'open' } });
    expect(summarize({ ...some, hasBoard: false, waitsFor: 'storyboard' }).needsYou?.board).toBe('make');
    expect(summarize(some).kind).toBe('done');
  });

  it('a change of the storyboard that was taken back leaves the finished video done', () => {
    seq = 0;
    const r = fold([start(['plan']), begin('plan'), event('error', 'plan', { kind: 'needs_answer', message: 'The storyboard changed after you approved it: part 1.', fix: '' }), end(false, 'plan', { secs: 0.3 })]);
    expect(summarize({ ...baseInput(r), hasBoard: true }).kind).toBe('needs-you');
    expect(summarize({ ...baseInput(r), hasBoard: true, holdOver: true })).toMatchObject({ kind: 'done', headline: 'The video is made', pill: { label: 'Done' }, needsYou: null, failure: null });
  });

  it('distinguishes a one-run hold from an unrelated render failure with unsigned groups', () => {
    const status = { ...signoff(['unsigned', 'unsigned', 'unsigned']), enforced: false };
    const render = (message: string) => fold([start(['render']), begin('render'), event('error', 'render', { kind: 'gate_failed', message }), end(false, 'render')]);
    const input = { ...baseInput(render('render failed')), signoff: status };
    expect(summarize(input).kind).toBe('failed');
    expect(summarize({ ...input, signoff: { ...status, enforced: true } }).kind).toBe('failed');
    expect(summarize({ ...input, renderHeld: true }).pill.label).toBe('Waiting for you');
    expect(summarize({ ...input, r: render('review.signoff is on and the final render needs cut, look and package signed') }).kind).toBe('needs-you');
    expect(summarize({ ...input, r: render('sign-off missing: look is not signed') }).kind).toBe('needs-you');
    const signed = { headline: 'All signed', kind: 'needs-you', pill: { label: 'Waiting for you' }, failure: null, needsYou: { group: null, next: 'build', covers: 'The video can be made now.' } };
    expect(summarize({ ...input, renderHeld: true, signoff: signoff(['signed', 'signed', 'signed']) })).toMatchObject(signed);
    // the project list knew it first: signed on another page or from the command line
    expect(summarize({ ...input, renderHeld: true, ready: 'signoff' })).toMatchObject(signed);
    // what a run of before said of the same hold
    const old = fold([start(['render']), begin('render'), event('error', 'render', { kind: 'internal', message: 'render never finished', fix: '' }), end(false, 'render')]);
    expect(summarize({ ...input, r: old, renderHeld: true, signoff: signoff(['signed', 'signed', 'signed']) })).toMatchObject(signed);
    // a render that did fail stays a failure, signed or not
    expect(summarize({ ...input, signoff: signoff(['signed', 'signed', 'signed']) }).kind).toBe('failed');
  });

  it('a cancelled run is stopped, not failed', () => {
    seq = 0;
    const r = fold([start(['matte']), begin('matte'), event('error', 'matte', { kind: 'interrupted', message: 'cancelled', fix: 'run again' }), end(false, 'matte')]);
    expect(summarize({ ...baseInput(r), stopped: { stage: 'matte', done: 3 } }).kind).toBe('stopped');
  });

  it('says the cost is unknown when the remedy starts outside a partial run', () => {
    seq = 0;
    const r = fold([start(['qa']), begin('qa'), event('gate', 'qa', { gate: 'bokeh_band_range', ok: false, warn_only: false }), event('error', 'qa', { kind: 'quality', message: 'QA: x.', fix: 'y' }), end(false, 'qa')]);
    const remedy = summarize({ ...baseInput(r) }).failure?.remedy;
    expect(remedy?.primary.costSecs).toBeNull();
    expect(costLine(remedy!.primary)).toBe('');
  });

  it('formats known, short, and unknown ETAs', () => {
    seq = 0;
    const known = fold([start(['render']), begin('render'), event('progress', 'render', { eta_s: 1560 })]);
    expect(summarize({ ...baseInput(known), active: true }).eta.text).toBe('About 26 min left');
    const short = fold([start(['render']), begin('render'), event('progress', 'render', { eta_s: 119 })]);
    expect(summarize({ ...baseInput(short), active: true }).eta.text).toBe('Less than 2 min');
    const unknown = fold([start(['render']), begin('render')]);
    expect(summarize({ ...baseInput(unknown), active: true }).eta).toEqual({ text: 'Estimating...', finish: null });
  });
});

describe('failures and remedies', () => {
  it('calculates a remedy cost across downstream DAG stages and uses only safe keys', () => {
    seq = 0;
    const deps = { bokeh: [], captions: [], render: ['bokeh', 'captions'], qa: ['render'] };
    const r = fold([start(Object.keys(deps), deps)]);
    const remedy = remedyFor(['bokeh_band_range'], 'qa', r, { bokeh: 120, captions: 20, render: 240, qa: 60 });
    expect(remedy.primary).toMatchObject({ label: 'Re-run with softer blur', from: 'bokeh', set: ['bokeh.strength=0.3'], costSecs: 420 });
    expect(costLine(remedy.primary)).toBe('The time left shows once it has started.');
    const skin = remedyFor(['skin_tone'], 'qa', r, {});
    const actions = [remedy.primary, remedy.fallback!, skin.primary, skin.fallback!];
    for (const action of actions) {
      for (const setting of action.set) expect(safeSetKeys).toContain(setting.split('=')[0]);
    }
  });

  it('uses the repair stage from the error event and never invents a retry for a new gate', () => {
    for (const from of ['render', null]) {
      const check = { id: 'new_gate', sentence: 'Server explanation.', rerun_from: from };
      const r = fold([start(['qa']), begin('qa'), event('gate', 'qa', { gate: check.id, ok: false, warn_only: false }),
        event('error', 'qa', { kind: 'gate_failed', message: 'technical', fix: '', failed_checks: [check] }), end(false, 'qa')]);
      const { failure } = summarize(baseInput(r));
      expect(failure?.why).toBe(check.sentence);
      if (from) expect(failure?.remedy?.primary.from).toBe(from);
      else expect(failure?.remedy).toBeNull();
    }
  });

  it('renders failure metadata', () => {
    const f = summarize(baseInput(fold([start(['matte']), begin('matte'), done('matte', 10), end(false, 'matte', { kind: 'tool', message: 'stopped', secs: 1140 })]))).failure!;
    expect(failureMeta(f)).toContain('Ran 19 min');
    expect(failureMeta(f)).toContain('1 of 1 stages kept');
  });
});

describe('compute line', () => {
  it.each([
    ['cpu', "Blur runs on this computer's CPU, piece 4 of 13."],
    ['gpu:RTX 5080', "Blur runs on this computer's GPU, piece 4 of 13."],
    ['remote:pc', "Blur runs on your PC's GPU, piece 4 of 13."],
    ['worker-5080', 'Blur runs on the remote 5080, piece 4 of 13.'],
    ['worker-gpu', 'Blur runs on a remote GPU, piece 4 of 13.'],
  ])('names %s in human terms', (backend, expected) => {
    seq = 0;
    const r = fold([start(['bokeh']), begin('bokeh'), event('device', 'bokeh', { backend }), event('progress', 'bokeh', { piece: 3, pieces: 13 })]);
    expect(computeLine(r, {})).toBe(expected);
  });

  it('returns null without a heavy running stage', () => {
    expect(computeLine(fold([start(['cut']), begin('cut')]), {})).toBeNull();
  });

  it('builds device and timing rows only for heavy stages in the run', () => {
    seq = 0;
    const r = fold([
      start(['cut', 'transcribe', 'bokeh', 'render']), begin('cut'), done('cut', 2),
      begin('transcribe'), event('device', 'transcribe', { backend: 'cpu' }), done('transcribe', 14),
      begin('bokeh'), event('device', 'bokeh', { backend: 'remote:pc' }), done('bokeh', 194),
    ]);
    expect(computeRows(r, { render: 80 })).toEqual([
      { stage: 'transcribe', name: 'Transcript', device: 'CPU', timing: 'done 14s' },
      { stage: 'bokeh', name: 'Blur', device: 'PC GPU', timing: 'done 3:14' },
      { stage: 'render', name: 'Render', device: 'Not run yet', timing: 'not started 1:20' },
    ]);
  });
});

it('preserves local and remote display names in status and device details', () => {
  const names = { local: 'edit-1', workers: [{ name: 'left_box', machine: 'Model A', address: '' }, { name: 'right', machine: 'Model B', address: '' }] };
  for (const [backend, label] of [['gpu:cuda', 'edit-1 · GPU'], ['cpu', 'edit-1 · CPU'], ['remote:Model A', 'left_box · GPU']]) {
    const r = fold([start(['skin']), begin('skin'), event('device', 'skin', { backend })]);
    expect(computeLine(r, {}, names)).toContain(label);
    expect(computeRows(r, {}, names)[0].device).toBe(label);
  }
});

it('reserves Answer for a pending decision outside a run or sign-off', () => {
  for (const kind of ['running', 'paused', 'done', 'failed']) {
    const summary = { kind, needsYou: null } as RunSummary;
    expect(offerAnswer(summary, true, false)).toBe(kind === 'done' || kind === 'failed');
    expect(offerAnswer(summary, false, false)).toBe(false);
    expect(offerAnswer(summary, true, true)).toBe(false);
  }
  expect(offerAnswer({ kind: 'needs-you', needsYou: { group: 'cut' } } as RunSummary, true, false)).toBe(false);
});
