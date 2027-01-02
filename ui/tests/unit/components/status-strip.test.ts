import { cleanup, fireEvent, render, screen, within } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import StatusStrip from '../../../src/components/StatusStrip.svelte';
import StoryboardMatch from '../../../src/components/StoryboardMatch.svelte';
import { app } from '../../../src/lib/app.svelte';
import { emptyRun, reduce } from '../../../src/lib/runModel';
import { summarize, type RunSummary } from '../../../src/lib/runState';

const callbacks = { ontoggle: vi.fn(), onremedy: vi.fn(), onsign: vi.fn(), onreview: vi.fn(), onoutputs: vi.fn(), onresume: vi.fn() };
const stage = (name: string, index: number) => ({ name, index, status: 'waiting', layer: 'picture', fraction: null, piece: null, pieces: null, frames: null, fps: null, eta_s: null, eta_updated: null, message: null, secs: null, cache: null, backend: null, engine: null, started: null, frame: null, previews: [], error: null, lane: null, waits_on: [], waits_known: false });
const base: RunSummary = { kind: 'running', pill: { label: 'Running', tone: 'running' }, headline: 'Rendering the video', eta: { text: 'About 2 min left', finish: 'done around 12:30' }, warnings: 0, failure: null, finishing: false, needsYou: null };

describe('StatusStrip', () => {
  afterEach(cleanup);
  it.each(['ask', 'auto', 'off'])('announces both missing items as they arrive in %s mode', async (mode) => {
    const card = 'Part 2, the card "Opening" is missing.', music = 'The music is missing.';
    const base = { schema: 'rushes.event/1' as const, seq: 1, t: 1, run: 'r' };
    const issue = mode === 'ask'
      ? { type: 'held', waits_for: 'storyboard' } as const
      : { type: 'error', kind: 'gate_failed', title: 'The edit stopped' } as const;
    const trouble = { ...base, ...issue, storyboard_missing: true, fix: 'Try again or edit the storyboard.' };
    let run = reduce(emptyRun(), { ...base, stage: 'audio', type: 'start', index: 1, of: 2, layer: 'picture' });
    const props = () => ({
      summary: summarize({ r: run, active: !run.ended, paused: false, lastSecs: {}, now: 0, signoff: null, stopped: null }),
      run, lastSecs: {}, oncontrol: vi.fn(), ...callbacks,
    });
    const { rerender } = render(StatusStrip, props());
    run = reduce(run, { ...trouble, stage: 'graphics', message: card });
    run = reduce(run, { ...base, type: 'progress', stage: 'audio', fraction: 0.5 });
    await rerender(props());
    const heading = document.querySelector('h1[aria-live]')!;
    expect(heading).toHaveTextContent(card);
    // While other steps still run: no button that does nothing, the progress stays, and one sentence says what is waited for.
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Pause' })).toBeEnabled();
    expect(screen.getByRole('progressbar', { name: 'Edit progress' })).toBeVisible();
    expect(screen.getByText('The remaining steps are finishing. You can continue after that.')).toBeVisible();
    run = reduce(run, { ...trouble, stage: 'audio', message: music });
    await rerender(props());
    expect(screen.getByText(new RegExp(music))).toBeVisible();
    run = reduce(run, {
      ...base, stage: null, type: 'run_end', ok: false, failed: mode === 'ask' ? null : 'graphics',
      ...(mode === 'ask' ? { waits_for: 'storyboard', storyboard_missing: true, message: card, fix: trouble.fix } : {}),
    });
    await rerender(props());
    expect(heading.textContent).toBe(card);
    expect(screen.getByText(new RegExp(music))).toBeVisible();
    expect(screen.queryByText(/remaining steps/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Edit storyboard' })).toBeEnabled();
  });
  it('offers storyboard edits for a picture outside the recording', () => {
    const message = 'Part 2, the picture river.mp4 has no time in the recording.';
    const run = reduce(emptyRun(), {
      schema: 'rushes.event/1', seq: 1, t: 1, run: 'r', type: 'held', stage: 'cut',
      waits_for: 'storyboard', storyboard_missing: true, message, fix: 'You can edit the storyboard.',
    });
    const summary = summarize({ r: run, active: true, paused: false, lastSecs: {}, now: 0, signoff: null, stopped: null });
    render(StatusStrip, { summary, run, lastSecs: {}, ...callbacks });
    expect(screen.getByRole('heading')).toHaveTextContent(message);
    expect(screen.queryByText(/approve the storyboard/i)).toBeNull();
  });
  it('names failed checks beside accepted differences and in the summary', async () => {
    const reason = 'the clip is 3.1 s, you asked for 4.5 s';
    const match = { parts: 12, faults: 1, as_approved: 12, differences: [
      { part: 4, state: 'adjusted', why: reason },
      { part: null, what: 'Title', state: 'fault', why: reason },
    ] };
    render(StoryboardMatch, { run: 'r', load: async () => ({ info: { storyboard_match: match } }) });
    const [adjustment, fault] = await screen.findAllByRole('listitem');
    expect(adjustment).not.toHaveTextContent('Failed check');
    expect(fault).toHaveTextContent('Failed check');
    expect(document.querySelector('summary')).toHaveTextContent('1 check failed');
    expect(document.querySelector('summary')).not.toHaveTextContent('All 12 parts as approved');
  });
  it('offers retry or storyboard edits when an approved picture is missing', async () => {
    const message = 'Part 1, the picture map.mp4 is missing.';
    const run = reduce(emptyRun(), {
      schema: 'rushes.event/1', seq: 5, t: 1, run: 'r', stage: null, type: 'run_end',
      ok: false, failed: null, waits_for: 'storyboard', storyboard_missing: true, message, fix: 'Check the file.',
    });
    const summary = summarize({ r: run, active: false, paused: false, lastSecs: {}, now: 0, signoff: null, stopped: null });
    const onretry = vi.fn(), onboard = vi.fn();
    render(StatusStrip, { summary, run, lastSecs: {}, ...callbacks, onretry, onboard });
    expect(screen.getByRole('heading')).toHaveTextContent(message);
    expect(screen.queryByText(/approve the storyboard/i)).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await fireEvent.click(screen.getByRole('button', { name: 'Edit storyboard' }));
    expect(onretry).toHaveBeenCalledOnce();
    expect(onboard).toHaveBeenCalledOnce();
  });
  it('shows an explained storyboard fault without denying its reason', async () => {
    const match = { parts: 1, faults: 1, as_approved: 0, differences: [{ part: 1, state: 'fault', why: 'the file ends there.' }] };
    render(StoryboardMatch, { run: 'r', load: async () => ({ info: { storyboard_match: match } }) });
    expect(await screen.findByRole('listitem')).toHaveTextContent(/[^.]\.$/); // one full stop
  });
  it('offers storyboard edits after an automatic failure', async () => {
    const message = 'Part 1, the picture map.mp4 is missing.';
    const base = { schema: 'rushes.event/1' as const, seq: 1, t: 1, run: 'r' };
    const failed = reduce(emptyRun(), {
      ...base, stage: 'broll', type: 'error', kind: 'gate_failed', storyboard_missing: true, message, detail: message, fix: 'Check the file.',
    });
    const run = reduce(failed, { ...base, seq: 2, stage: null, type: 'run_end', ok: false, failed: 'broll' });
    const summary = summarize({ r: run, active: false, paused: false, lastSecs: {}, now: 0, signoff: null, stopped: null });
    const onboard = vi.fn();
    render(StatusStrip, { summary, run, lastSecs: {}, ...callbacks, onboard });
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeEnabled();
    await fireEvent.click(screen.getByRole('button', { name: 'Edit storyboard' }));
    expect(onboard).toHaveBeenCalledOnce();
  });
  it('shows running ETA without an action', () => {
    render(StatusStrip, { summary: base, run: emptyRun(), lastSecs: {}, ...callbacks });
    expect(screen.getByText('about 2 min left')).toBeInTheDocument();
    expect(screen.queryByText(/elapsed/)).toBeNull(); // no start time, no clock
    expect(screen.queryByRole('button', { name: /Re-run/ })).toBeNull();
  });
  it('offers Pause, and Cancel where the server cannot hold a run', () => {
    const show = () => render(StatusStrip, { summary: base, run: emptyRun(), lastSecs: {}, oncontrol: vi.fn(), ...callbacks });
    show();
    expect(screen.getByRole('button', { name: 'Pause' })).toBeVisible();
    cleanup();
    app.caps.pause = false;
    show();
    expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeVisible();
    delete app.caps.pause;
  });
  it('counts the current step and omits an unknown estimate', () => {
    const run = emptyRun();
    run.run = 'r1';
    run.order = ['ingest', 'render'];
    run.started = Date.now() / 1000 - 75;
    run.stages = { ingest: { ...stage('ingest', 0), status: 'done' }, render: { ...stage('render', 1), status: 'running', started: run.started } } as never;
    const { container } = render(StatusStrip, { summary: { ...base, eta: { text: 'Estimating...', finish: null } }, run, lastSecs: {}, ...callbacks });
    expect(screen.getByText('Step 2 of 2')).toBeVisible();
    expect(container.querySelector('.eta')).toBeNull();
    expect(container.querySelector('h1')).toHaveTextContent('Rendering the video');
  });
  it('a run paused before its first word does not show the progress of the one before it', async () => {
    const run = emptyRun();
    Object.assign(run, { run: 'r1', order: ['ingest'], ended: true, ok: true, stages: { ingest: { ...stage('ingest', 0), status: 'done' } } });
    const summary = summarize({ r: run, active: true, starting: true, paused: true, lastSecs: {}, now: 0, signoff: null, stopped: null });
    const { rerender } = render(StatusStrip, { summary, run, lastSecs: {}, ...callbacks });
    expect(screen.getByRole('progressbar')).not.toHaveAttribute('aria-valuenow');
    expect(screen.queryByText(/^Step/)).toBeNull();
    await rerender({ summary: { ...summary, starting: undefined }, run, lastSecs: {}, ...callbacks }); // paused in the middle: its own progress
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
  });
  it('offers one next action when finished', async () => {
    const run = emptyRun();
    run.order = ['ingest'];
    run.stages = { ingest: { ...stage('ingest', 0), status: 'done' } } as never;
    const { rerender } = render(StatusStrip, { summary: base, run, lastSecs: {}, ...callbacks });
    expect(screen.getByRole('progressbar')).toBeVisible();
    await rerender({ summary: { ...base, kind: 'done', headline: 'Finished in 1:04 · 29 s video · 17 of 17 checks passed', eta: { text: '', finish: null } }, run, lastSecs: {}, ...callbacks });
    expect(screen.queryByRole('list', { name: 'Phases' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Review' })).toHaveClass('primary');
    expect(screen.queryByRole('progressbar')).toBeNull();
  });
  it('keeps the video available but never suggests publishing after render alone, even when signed', async () => {
    const run = reduce(emptyRun(), { schema: 'rushes.event/1', seq: 1, run: 'r', t: 8, type: 'done', stage: 'render', cache: 'miss', secs: 8 });
    run.ended = run.ok = true;
    const summary = summarize({ r: run, video: true, active: false, paused: false, lastSecs: {}, now: 8, signoff: null, stopped: null });
    const oncheck = vi.fn();
    render(StatusStrip, { summary, run, master: true, allSigned: true, lastSecs: {}, ...callbacks, oncheck });
    expect(screen.queryByText('Publish')).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: 'Run final check' }));
    expect(oncheck).toHaveBeenCalledOnce();
  });
  it('shows the sign-off control for needs-you', () => {
    const summary: RunSummary = { ...base, kind: 'needs-you', headline: 'Waiting for you to sign off the look', eta: { text: '', finish: null }, needsYou: { title: 'Waiting for you to sign off the look', covers: 'the picture', group: 'look', next: 'sign', steps: [] } };
    render(StatusStrip, { summary, run: emptyRun(), lastSecs: {}, ...callbacks });
    expect(screen.getByRole('button', { name: 'Sign off the look' })).toHaveClass('primary');
  });
  it('opens Review without signing the cut', async () => {
    const run = { ...emptyRun(), ended: true, ok: false, waitsFor: { waits_for: 'signoff', group: 'cut', message: '', fix: '' } as const };
    const summary = summarize({ r: run, active: false, paused: false, lastSecs: {}, now: 0, signoff: null, stopped: null });
    const onreview = vi.fn(), onsign = vi.fn();
    render(StatusStrip, { summary, run, lastSecs: {}, ...callbacks, onreview, onsign });
    await fireEvent.click(screen.getByRole('button', { name: 'Watch the cut' }));
    expect(onreview).toHaveBeenCalledOnce();
    expect(onsign).not.toHaveBeenCalled();
  });
  it('shows both plain-language repair choices for failure', () => {
    const action = { label: 'Re-run with softer blur', from: 'bokeh', set: ['bokeh.strength=0.3'], costSecs: 10 };
    const summary: RunSummary = { ...base, kind: 'failed', headline: 'The final check failed', eta: { text: '', finish: null }, failure: { said: "", title: 'The final check failed', why: 'The blur looks uneven.', stoppedAt: '', ranSecs: 10, kept: { done: 2, total: 3 }, gates: [], passed: 2, technical: { stage: 'qa', kind: 'gate_failed', gates: [], fix: null, message: 'raw diagnostic', reportable: false }, remedy: { primary: action, fallback: { ...action, label: 'Turn blur off and re-run' } } } };
    render(StatusStrip, { summary, run: emptyRun(), lastSecs: {}, ...callbacks, detailsOpen: true });
    expect(screen.getByRole('alert')).toHaveTextContent('The final check failed');
    expect(screen.getByRole('button', { name: 'Re-run with softer blur' })).toHaveClass('primary');
    expect(screen.getByRole('button', { name: 'Turn blur off and re-run' })).toBeInTheDocument();
  });
  it('groups the server sentences by fix and only offers a retry after a change', async () => {
    const run = emptyRun();
    const checks = Array.from({ length: 5 }, (_, i) => ({
      id: `check_${i}`, sentence: `Server sentence ${i}.`, time: null, value: null, limit: null,
      fixable: true, profile_key: 'screen.crop_chrome', command: null, fix: 'Inspect the crop.',
    }));
    run.ended = true;
    run.ok = false;
    run.failed = 'qa';
    run.endError = { kind: 'gate_failed', message: 'diagnostic', fix: '', failed_checks: checks };
    const summary = summarize({ r: run, active: false, paused: false, lastSecs: {}, now: 0, signoff: null, stopped: null });
    const onretry = vi.fn();
    const props = { summary, run, lastSecs: {}, ...callbacks, detailsOpen: true, onretry };
    const { rerender } = render(StatusStrip, props);
    expect(screen.queryByText('Watch the video')).toBeNull();
    expect(screen.queryByText('Try again')).toBeNull();
    expect(screen.getByText('See the repair step')).toBeVisible();
    // #684: five checks that name one setting are one entry: its first sentence, and how many more
    expect(within(screen.getByRole('list', { name: 'Failed checks by fix' })).getAllByRole('listitem')).toHaveLength(1);
    expect(screen.getAllByText(/Server sentence/)).toHaveLength(1);
    expect(screen.getByText('and 4 more')).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('5 checks failed');
    await rerender({ ...props, master: true, changed: true });
    const watch = screen.getByRole('button', { name: 'Watch the video' });
    expect(watch).toHaveClass('primary');
    await fireEvent.click(watch);
    expect(callbacks.onoutputs).toHaveBeenCalledOnce();
    await fireEvent.click(screen.getByText('Try again'));
    expect(onretry).toHaveBeenCalledOnce();
  });

  // #684: the qa.json of a run that failed 11 gates, as its failed_checks reach the error event.
  it('says how many checks failed, one entry per fix group, and leads with the fix that clears the most', async () => {
    const c = (id: string, profile_key: string | null, rerun_from: string | null, sentence = `${id} sentence.`) => ({ id, sentence, time: null, value: null, limit: null, fixable: true, profile_key, command: null, rerun_from });
    const checks = [
      c('pauses', 'cut.max_pause', null, 'There is a long pause between words.'),
      c('caption_broll_text', null, 'captions'),
      c('edit_no_repeats', 'cut.repeats', null),
      c('matte_stability', 'matte.engine', null, 'The outline of the person flickers.'),
      c('matte_interior_dips', 'matte.params.precision', 'matte'),
      c('matte_strands', null, 'matte'),
      c('bokeh_halo', 'bokeh.strength', null, 'The background blur leaves a bright outline around the person.'),
      c('bokeh_band_range', 'bokeh.strength', null),
      c('bokeh_halo_p90', 'bokeh.strength', null),
      c('broll_no_bars', 'broll.fit', 'broll'),
      c('camoverlay_interior_alpha', 'camoverlay.style', 'matte'),
    ];
    const run = emptyRun();
    run.order = ['cut', 'broll', 'matte', 'bokeh', 'captions', 'render', 'qa'];
    run.ended = true;
    run.ok = false;
    run.failed = 'qa';
    run.endError = { kind: 'gate_failed', message: 'gates failed', fix: '', detail: 'The result did not pass a quality check.', failed_checks: checks };
    const lastSecs = { cut: 10, broll: 20, matte: 300, bokeh: 120, captions: 20, render: 240, qa: 60 };
    const summary = summarize({ r: run, active: false, paused: false, lastSecs, now: 0, signoff: null, stopped: null });
    expect(summary.pill.label).toBe('11 checks failed');
    const onremedy = vi.fn(); const onreview = vi.fn();
    render(StatusStrip, { summary, run, lastSecs, ...callbacks, detailsOpen: true, onremedy, onreview, master: true });
    expect(screen.getByRole('alert')).toHaveTextContent('11 checks failed');
    const groups = within(screen.getByRole('list', { name: 'Failed checks by fix' })).getAllByRole('listitem');
    expect(groups.map((g) => g.querySelector('.label')!.textContent)).toEqual(['Cut-out of the person', 'Background blur', 'Cuts and pauses', 'Captions over B-roll', 'B-roll']);
    expect(groups.map((g) => g.querySelector('.count')!.textContent)).toEqual(['4 checks', '3 checks', '2 checks', '1 check', '1 check']);
    // the primary is the fix for the most failures (the cut-out, 4), not the first gate's or the blur's
    const primary = screen.getAllByRole('button').filter((b) => b.classList.contains('primary') && !/Watch/.test(b.textContent!));
    expect(primary).toHaveLength(0); // with the video there, Watch is the one primary
    const top = screen.getByRole('button', { name: 'Re-run from the person cut-out' });
    expect(top.closest('.actions')).not.toBeNull();
    // each other group has its own fix, or a way to review it
    expect(within(groups[1]).getByRole('button', { name: 'Re-run with softer blur' })).toBeVisible();
    expect(within(groups[3]).getByRole('button', { name: 'Re-run from the captions' })).toBeVisible();
    await fireEvent.click(within(groups[2]).getByRole('button', { name: 'Review' }));
    expect(onreview).toHaveBeenCalledOnce();
    expect(within(groups[4]).getByRole('button', { name: 'Review' })).toBeVisible();
    await fireEvent.click(within(groups[1]).getByRole('button', { name: 'Re-run with softer blur' }));
    expect(onremedy).toHaveBeenCalledWith(expect.objectContaining({ from: 'bokeh', set: ['bokeh.strength=0.3'] }));
    // the leading fix has not started: its line says when a time comes, and claims none
    expect(screen.getByText(/The time left shows once it has started\./)).toBeVisible();
    expect(screen.queryByText(/\d+ min/)).toBeNull();
  });

  it('keeps diagnostics local and copies only public metadata', async () => {
    const run = emptyRun();
    const message = "EDL rejected by the validator:\n  boundary 181.78s falls inside kept word 'effectively.'";
    const fix = 'check private-project/edits.json keep/cut for that sentence, or raise cut.pre_roll';
    run.ended = true;
    run.ok = false;
    run.failed = 'cut';
    run.endError = { kind: 'stage_failed', message, fix, detail: 'A word would be split at 3:01.', reportable: true };
    const summary = summarize({ r: run, active: false, paused: false, lastSecs: {}, now: 0, signoff: null, stopped: null, videoSecs: null });
    const { container } = render(StatusStrip, { summary, run, lastSecs: {}, ...callbacks, detailsOpen: true });
    expect(screen.getByRole('alert')).toHaveTextContent('Rushes could not finish the cut');
    expect(screen.getByText('A word would be split at 3:01.')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeEnabled();
    expect(container.textContent).not.toMatch(/Nothing was published|time unknown/);
    const details = screen.getByText('Technical details').closest('details')!;
    expect(details.open).toBe(false);
    const report = details.querySelector('pre')!.textContent;
    for (const text of [message, fix, 'Stage: cut']) {
      expect(report).toContain(text);
      expect(container.textContent!.split(text)).toHaveLength(2);
    }
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    try {
      await fireEvent.click(screen.getByRole('button', { name: 'Copy report' }));
      expect(writeText).toHaveBeenCalledWith('Stage: cut\nKind: stage_failed');
      expect(await screen.findByText('Report copied')).toBeInTheDocument();
      writeText.mockRejectedValueOnce(new Error('denied'));
      await fireEvent.click(screen.getByRole('button', { name: 'Copy report' }));
      await screen.findByText('Report selected. Use Copy on your device.');
      expect(getSelection()?.toString()).toBe('Stage: cut\nKind: stage_failed');
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
