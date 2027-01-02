import { describe, expect, it } from 'vitest';
import safeSetKeys from '../../mock/safe-set-keys.json';
import { emptyRun, reduceAll, withSchedStatus, withStatus } from '../../src/lib/runModel';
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
  it('shows checking while the pause or resume answer is late', () => {
    const r = fold([start(['render']), begin('render')]);
    const summary = summarize({ ...baseInput(r), active: true, checking: true });
    expect(summary).toMatchObject({ headline: 'Checking', pill: { label: 'Checking' } });
  });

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
  it.each(['done', 'failed'])('a render alone cannot inherit a previous %s final check', (status) => {
    const stages = { render: { status: 'done' }, qa: { status, lane: 'local-cpu' } };
    const r = fold([start(['render']), begin('render'), done('render', 8), end(true, null, { secs: 8 })]);
    for (const run of [withSchedStatus(r, stages), withStatus(r, stages)]) {
      expect(summarize({ ...baseInput(run), video: true })).toMatchObject({
        kind: 'done', failure: null, pill: { label: 'Checks needed', tone: 'neutral' },
        headline: 'Finished in 8.0s · Run the final check',
      });
    }
  });

  it('keeps a partial command, a skipped check and an empty check neutral', () => {
    for (const events of [
      [start(['captions']), begin('captions'), event('gate', 'captions', { gate: 'words', ok: true }), done('captions')],
      [start(['qa']), event('done', 'qa', { cache: 'skip' })],
      [start(['qa']), begin('qa'), done('qa')],
      [start(['qa']), begin('qa'), event('gate', 'qa', { gate: 'sound', ok: true })],
    ]) {
      const summary = summarize(baseInput(fold([...events, end(true)])));
      expect(summary).toMatchObject({ kind: 'done', failure: null, pill: { tone: 'neutral' } });
      expect(summary.headline).not.toMatch(/passed|0 of 0|video/);
    }
  });

  it('a cache hit needs a saved result and a new render never borrows one', () => {
    const cached = baseInput(fold([start(['qa']), event('done', 'qa', { cache: 'hit' }), end(true)]));
    const checks = { passed: 2, warned: 0, failed: 0 };
    expect(summarize(cached).pill.tone).toBe('neutral');
    expect(summarize({ ...cached, checks }).headline).toContain('2 of 2 checks passed');
    const render = baseInput(fold([start(['render']), done('render'), end(true)]));
    expect(summarize({ ...render, checks }).pill.tone).toBe('neutral');
  });

  it('counts only final checks and keeps nonblocking warnings distinct', () => {
    const run = fold([start(['render', 'qa']), event('gate', 'render', { gate: 'other', ok: true }), done('render'),
      begin('qa'), event('gate', 'qa', { gate: 'sound', ok: true }),
      event('gate', 'qa', { gate: 'picture', ok: false, warn_only: true }), done('qa'), end(true)]);
    expect(summarize(baseInput(run))).toMatchObject({
      kind: 'done', failure: null, warnings: 1, pill: { label: '1 warning', tone: 'warning' },
      headline: expect.stringContaining('1 of 2 checks passed · 1 warning'),
    });
    // The project list can still have the prior result when the run finishes.
    expect(summarize({ ...baseInput(run), checks: { passed: 2, warned: 0, failed: 0 } }).pill.tone).toBe('warning');
  });

  it('uses the completed report for later warnings and drops a pass when its video or report is gone', () => {
    const input = baseInput(fold([start(['qa']), begin('qa'), event('gate', 'qa', { gate: 'sound', ok: true }), done('qa'), end(true)]));
    expect(summarize({ ...input, checks: { passed: 1, warned: 1, failed: 0 } }).pill).toEqual({ label: '1 warning', tone: 'warning' });
    for (const result of [{ video: false }, { checks: null }, { checks: { passed: 0, warned: 0, failed: 0 } }]) {
      expect(summarize({ ...input, ...result })).toMatchObject({ checksPassed: false, pill: { tone: 'neutral' } });
    }
  });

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
    expect(summary.failure?.title).toBe('The final check failed');
    expect(summary.failure?.why).toContain('blur edge width');
    expect(summary.failure?.technical.message).toBe(message);
    expect(summary.failure?.remedy?.primary.label).toBe('Re-run with softer blur');
  });

  // #988: the headline, the panel beside the video (it shows `failure.said`) and the status bar take one sentence.
  it.each([
    { what: 'all checks passed', failed: 0, video: true, headline: 'Finished in 9.0s · 2 of 2 checks passed', bar: 'Done · checks passed' },
    { what: 'one check failed, with a video', failed: 1, video: true, headline: 'The video is made, but 1 check failed', bar: '1 check failed' },
    { what: 'checks failed, with a video', failed: 6, video: true, headline: 'The video is made, but 6 checks failed', bar: '6 checks failed' },
    { what: 'checks failed, without a video', failed: 6, video: false, headline: '6 checks failed', bar: '6 checks failed' },
  ])('$what: one sentence for the result', ({ failed, video, headline, bar }) => {
    seq = 0;
    const checks = Array.from({ length: failed }, (_, i) => ({ id: `check_${i}`, sentence: `Check ${i}.`, time: null, value: null, limit: null, fixable: true, profile_key: null, command: null }));
    const r = fold([
      start(['qa']), begin('qa'), event('gate', 'qa', { gate: 'a', ok: true, warn_only: false }), event('gate', 'qa', { gate: 'b', ok: !failed, warn_only: false }),
      ...(failed ? [event('error', 'qa', { kind: 'gate_failed', message: 'gates failed', fix: '', failed_checks: checks }), end(false, 'qa')] : [done('qa'), end(true, null, { secs: 9 })]),
    ]);
    const summary = summarize({ ...baseInput(r), video });
    expect(summary.headline).toBe(headline);
    expect(summary.pill.label).toBe(bar);
    if (failed) expect(summary.failure!.said).toBe(headline);
    else expect(summary.failure).toBeNull();
  });

  it('a step that failed a check of its own keeps its own words, and nothing speaks of the final check', () => {
    seq = 0;
    const r = fold([start(['render', 'qa']), begin('render'), event('gate', 'render', { gate: 'g', ok: false, warn_only: false }), event('error', 'render', { kind: 'gate_failed', message: 'x', fix: '' }), end(false, 'render')]);
    const summary = summarize({ ...baseInput(r), video: true });
    expect(summary.pill.label).toBe('Failed');
    expect(summary.headline).toBe(summary.failure!.title);
  });

  it('a stopped run says that it stopped, and nothing of a check or a video', () => {
    seq = 0;
    const r = fold([start(['cut', 'qa']), begin('cut')]);
    const summary = summarize({ ...baseInput(r), stopped: { stage: 'cut', done: 0 }, video: true });
    expect([summary.headline, summary.pill.label, summary.failure]).toEqual([expect.stringMatching(/^Stopped · /), 'Stopped', null]);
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

  it('a run that waits for the storyboard is no failure', () => {
    seq = 0;
    const error = { kind: 'gate_failed', title: 'The storyboard comes first', message: 'The storyboard is waiting for your approval. Nothing heavy starts before that.', fix: 'look at it' };
    const got = summarize(baseInput(fold([start(['plan', 'cut']), begin('plan'), event('error', 'plan', error), end(false, 'plan')])));
    expect(got).toMatchObject({ kind: 'needs-you', failure: null, headline: 'Waiting for you to approve the storyboard', needsYou: { group: null, covers: error.message } });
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
    expect(summarize(all)).toMatchObject({ kind: 'needs-you', failure: null, headline: 'Everything is signed off', needsYou: { next: 'build' } });
    expect(summarize({ ...all, starting: true })).toMatchObject({ kind: 'starting', failure: null, needsYou: null, headline: 'Starting the run' });
    // paused before its first word: the button must say Resume, which is what it does
    expect(summarize({ ...all, starting: true, paused: true })).toMatchObject({ kind: 'paused', headline: 'Paused' });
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

  it('a failure in this run outranks an older interruption, and a sign-off failure without status is still a failure', () => {
    seq = 0;
    const failed = fold([start(['qa']), begin('qa'), event('gate', 'qa', { gate: 'bokeh_halo_p90', ok: false, warn_only: false }), event('error', 'qa', { kind: 'quality', message: 'QA: The halo is too strong.', fix: 'lower' }), end(false, 'qa')]);
    const s1 = summarize({ ...baseInput(failed), stopped: { stage: 'matte', done: 9 } });
    expect(s1.kind).toBe('failed');
    expect(s1.failure?.remedy?.primary.label).toBe('Re-run with softer blur');
    seq = 0;
    const held = fold([start(['render']), begin('render'), event('error', 'render', { kind: 'signoff', message: 'Sign-off required', fix: 'sign' }), end(false, 'render')]);
    expect(summarize({ ...baseInput(held), signoff: null }).kind).toBe('failed');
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
    expect(summarize({ ...input, renderHeld: true, signoff: signoff(['signed', 'signed', 'signed']) }).needsYou).toBeNull();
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

it('a run that waits for its person says so, and nothing failed', () => {
  seq = 0;
  const r = fold([start(['cut', 'matte', 'bokeh']), begin('cut'), done('cut', 2), begin('matte'), event('held', 'matte', { waits_for: 'signoff', group: 'cut', message: 'x', fix: '', secs: 0 }), event('run_end', null, { ok: false, failed: null, waits_for: 'signoff', group: 'cut' })]);
  expect([r.waitsFor?.group, r.failed, r.stages.matte.status]).toEqual(['cut', null, 'waiting']);
  const s = summarize({ r, active: false, paused: false, lastSecs: {}, now: 0, signoff: null, stopped: null });
  expect([s.kind, s.headline, s.failure]).toEqual(['needs-you', 'Waiting for you to sign off the cut', null]);
  const board = summarize({ r: { ...r, waitsFor: { waits_for: 'storyboard', message: '', fix: '' } }, active: false, paused: false, lastSecs: {}, now: 0, signoff: null, stopped: null });
  expect(board.headline).toBe('Waiting for you to approve the storyboard');
});

describe('a question answered elsewhere', () => {
  const waits = (group: 'cut' | 'look' | 'package') => fold([start(['cut', 'matte']), event('run_end', null, { ok: false, failed: null, waits_for: 'signoff', group })]);
  const say = (group: 'cut' | 'look' | 'package', status: SignoffStatus) => summarize({ ...baseInput(waits(group)), signoff: status }).needsYou;
  const early = (status: SignoffStatus): SignoffStatus => ({ ...status, groups: status.groups.map((g) => (g.group === 'cut' ? g : { ...g, missing: [g.group === 'look' ? 'camoverlay' : 'captions'], can_sign: false })) });

  it('goes on when the cut is signed and the look is not made yet', () => {
    expect(say('cut', early(signoff(['signed', 'unsigned', 'unsigned'])))).toMatchObject({ group: null, next: 'build', resumes: true, title: 'The cut is signed off' });
  });
  it('asks as before while it is open', () => {
    expect(say('cut', early(signoff(['unsigned', 'unsigned', 'unsigned'])))).toMatchObject({ group: 'cut' });
    expect(say('cut', early(signoff(['stale', 'unsigned', 'unsigned'])))).toMatchObject({ group: 'cut' });
  });
  it('offers nothing that cannot be signed', () => {
    const status = signoff(['signed', 'unsigned', 'unsigned']);
    status.groups[1] = { ...status.groups[1], missing: ['audio'], can_sign: false };
    expect(say('look', status)).toMatchObject({ group: null, next: 'build', resumes: true, title: 'The look is not ready to sign off' });
  });
  it('asks for the next one when that can be signed, and for none when all are', () => {
    expect(say('look', signoff(['signed', 'signed', 'unsigned']))).toMatchObject({ group: 'package' });
    expect(say('look', signoff(['signed', 'signed', 'signed']))).toMatchObject({ group: null, next: 'build', title: 'Everything is signed off' });
  });
});
