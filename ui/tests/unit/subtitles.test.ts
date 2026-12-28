import { fireEvent, render } from '@testing-library/svelte';
import ShapePanel from '../../src/components/ShapePanel.svelte';
import { Session } from '../../src/lib/session.svelte';
import { describe, expect, it, vi } from 'vitest';
import { besideWaiting, choose, legacyCaptions, subtitlesOf, SUBTITLES_ID, waiting, withSubtitles } from '../../src/lib/subtitles';
import { changesFrom, withChanges, type Change } from '../../src/lib/changes';
import { sayFacts, sayWhat } from '../../src/lib/styleWords';
import { drawing } from '../../src/lib/styleDrawing';

const wide = { 'render.width': 1920, 'render.height': 1080 }, tall = { 'render.width': 1080, 'render.height': 1920 };

describe('subtitles', () => {
  it('shows what a style does, also one from before the choice', () => {
    expect(subtitlesOf({ ...wide, 'captions.subtitles': 'off' })).toBe('off');
    expect(subtitlesOf({ ...wide, 'captions.subtitles': 'as_set', 'captions.burn': true })).toBe('on');
    expect(subtitlesOf({ ...wide, 'captions.subtitles': 'as_set', 'captions.burn': false })).toBe('auto');
    expect(subtitlesOf({ ...tall, 'captions.subtitles': 'as_set', 'captions.burn': false })).toBe('off');
    expect(subtitlesOf({ 'captions.mode': 'off' })).toBe('off');
    expect(subtitlesOf(undefined)).toBe('auto');
    const legacy = { ...tall, 'captions.subtitles': 'as_set', 'captions.burn': false, 'captions.mode': 'running' };
    expect(sayWhat(legacy).find((r) => r.key === 'captions.burn')?.value).toBe('in Shorts only');
    expect(sayFacts(legacy)).not.toContain('no captions');
  });
  it('proposes just the current piece with the intro included in its clock', async () => {
    const { app } = await import('../../src/lib/app.svelte');
    const feedback = app.caps.feedback;
    app.caps.feedback = true;
    const profile = { 'captions.subtitle_parts': [{ from: 5, to: 7, show: false }] };
    const parse = vi.spyOn(app.client, 'parseDirection').mockResolvedValue({ understood: true, via: 'rules', message: 'Off', changes: [{ profile, say: 'Off', t: 1, stage: 'captions' }] });
    const s = new Session('take', 'talking-head');
    const pack = { subtitles: 'on' as const, master_offset_s: 2, cuts: [{ out0: 0, out1: 1 }, { out0: 1, out1: 3 }] };
    const panel = render(ShapePanel, { s, at: 1.5, pack });
    try {
      await fireEvent.click(panel.getByRole('button', { name: 'Look' }));
      await fireEvent.click(panel.getByRole('button', { name: 'Off for this part' }));
      expect(parse.mock.calls[0][2]).toMatchObject({ text: 'subtitles off from 3 to 5', at: 1.5 });
      expect(s.feedbackFile().profile).toEqual(profile);
    } finally {
      panel.unmount();
      parse.mockRestore();
      app.caps.feedback = feedback;
    }
  });
  it('retires the unchanged Off with its part and keeps a rejected setting across reload', async () => {
    const { app } = await import('../../src/lib/app.svelte');
    const save = vi.spyOn(app.client, 'saveFeedback').mockResolvedValue({});
    const part = [{ from: 10, to: 11, show: true }];
    const before = new Session('take', 'talking-head');
    before.changes = besideWaiting(choose([], 'off', 'off', true), [
      { id: 'profile:captions.subtitle_parts', label: 'part', profile: { 'captions.subtitle_parts': part, 'captions.size': 0.1 } }
    ]).got;
    try {
      const s = new Session('take', 'talking-head');
      s.changes = changesFrom(JSON.parse(JSON.stringify(before.feedbackFile())));
      expect(s.feedbackFile().profile).toEqual({ 'captions.subtitles': 'off', 'captions.subtitle_parts': part, 'captions.size': 0.1 });
      await s.dropApplied([], [
        { source: 'profile', path: 'profile.captions.subtitles', op: 'set', value: 'off' },
        { source: 'profile', path: 'profile.captions.subtitle_parts', op: 'set', value: part }
      ]);
      const next = new Session('take', 'talking-head');
      next.changes = changesFrom(JSON.parse(JSON.stringify(save.mock.calls[0][2])));
      expect(next.feedbackFile().profile).toEqual({ 'captions.size': 0.1 });
    } finally {
      save.mockRestore();
    }
  });
  it('draws a style with them only where the video would have them', () => {
    expect(drawing(withSubtitles(wide, 'auto')).captions).toBeNull();
    expect(drawing(withSubtitles(tall, 'auto')).captions).not.toBeNull();
    expect(drawing(withSubtitles(wide, 'on')).captions).not.toBeNull();
    expect(drawing(withSubtitles(tall, 'off')).captions).toBeNull();
  });
  it('waits for Apply, and goes when it is what the video has', () => {
    const one = choose([], 'auto', 'off');
    expect(one).toMatchObject([{ id: SUBTITLES_ID, profile: { 'captions.subtitles': 'off' }, label: 'Subtitles off' }]);
    expect(waiting(one)).toBe('off');
    expect(waiting(choose(one, 'auto', 'on'))).toBe('on');
    expect(choose(one, 'auto', 'auto')).toEqual([]);
    expect(changesFrom(withChanges({ decisions: [], notes: [] } as never, one))).toMatchObject([{ id: SUBTITLES_ID, label: 'Subtitles off' }]);
  });
  it.each(['shorts', 'off'] as const)('can replace legacy %s with an explicit Off', async (legacy) => {
    const s = new Session('take', 'talking-head');
    expect(legacyCaptions({ ...tall, 'captions.burn': false, 'captions.mode': legacy === 'off' ? 'off' : 'running' })).toBe(legacy);
    const panel = render(ShapePanel, { s, pack: { subtitles: 'off', legacy_captions: legacy, cuts: [] } });
    await fireEvent.click(panel.getByRole('button', { name: 'Look' }));
    expect(panel.getByText(legacy === 'shorts' ? 'Subtitles in Shorts only.' : 'No subtitles or subtitle files.')).toBeVisible();
    await fireEvent.click(panel.getByRole('radio', { name: 'Off' }));
    expect(s.feedbackFile().profile).toEqual({ 'captions.subtitles': 'off' });
    panel.unmount();
  });
  it('lets Off clear saved parts even when the rest is already off', async () => {
    const s = new Session('take', 'talking-head');
    const panel = render(ShapePanel, { s, pack: { subtitles: 'off', has_subtitle_parts: true, cuts: [] } });
    await fireEvent.click(panel.getByRole('button', { name: 'Look' }));
    expect(panel.getByText('Some parts have their own setting.')).toBeVisible();
    await fireEvent.click(panel.getByRole('radio', { name: 'Off' }));
    expect(s.feedbackFile().profile).toEqual({ 'captions.subtitles': 'off' });
    panel.unmount();
  });
  it('keeps what waits beside a part, and drops the parts for a choice for the whole video', () => {
    const part = (from: number, more = {}): Change => ({ id: 'profile:captions.subtitle_parts', profile: { 'captions.subtitle_parts': [{ from, to: from + 1, show: false }], ...more }, label: `part ${from}` });
    const two = besideWaiting([part(1)], [part(5)]);
    expect(two.old).toEqual([]);
    expect(two.got[0].profile!['captions.subtitle_parts']).toHaveLength(2);
    expect(two.got[0].label).toBe('part 1; part 5');
    const held = besideWaiting(choose([], 'auto', 'off'), [part(5, { 'captions.subtitles': 'on' })]);
    expect(held.got[0].profile!['captions.subtitles']).toBe('off');
    const cleared = besideWaiting([part(1)], choose([], 'auto', 'off'));
    expect(cleared.old).toEqual([]);
    const next = { from: 10, to: 11, show: true };
    const after = besideWaiting(cleared.got, [part(10, { 'captions.subtitle_parts': [next] })]);
    expect(after.got[0].profile).toEqual({ 'captions.subtitles': 'off', 'captions.subtitle_parts': [next] });
  });
  it('does not call a wide video with a subtitle file one without captions', () => {
    const f = { ...wide, 'captions.subtitles': 'auto', 'captions.burn': false };
    expect(sayFacts(f)).not.toContain('captions');
    expect(sayWhat(f).find((r) => r.key === 'captions.burn')?.value).toBe('in Shorts only');
    expect(sayFacts({ ...f, 'captions.subtitles': 'off' })).toBe('No captions');
  });
});
