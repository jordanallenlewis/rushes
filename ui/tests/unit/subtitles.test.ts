import { fireEvent, render } from '@testing-library/svelte';
import ShapePanel from '../../src/components/ShapePanel.svelte';
import { Session } from '../../src/lib/session.svelte';
import { describe, expect, it } from 'vitest';
import { besideWaiting, choose, subtitlesOf, SUBTITLES_ID, waiting, withSubtitles } from '../../src/lib/subtitles';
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
  it('lets Off clear saved parts even when the rest is already off', async () => {
    const s = new Session('take', 'talking-head');
    const panel = render(ShapePanel, { s, subtitles: 'off', hasParts: true });
    await fireEvent.click(panel.getByRole('button', { name: 'Look' }));
    expect(panel.getByText('Some parts have their own setting.')).toBeVisible();
    await fireEvent.click(panel.getByRole('radio', { name: 'Off' }));
    expect(s.feedbackFile().profile).toEqual({ 'captions.subtitles': 'off' });
  });
  it('keeps what waits beside a part, and drops the parts for a choice for the whole video', () => {
    const part = (from: number, more = {}): Change => ({ id: 'profile:captions.subtitle_parts', profile: { 'captions.subtitle_parts': [{ from, to: from + 1, show: false }], ...more }, label: `part ${from}` });
    const two = besideWaiting([part(1)], [part(5)]);
    expect(two.old).toEqual([]);
    expect(two.got[0].profile!['captions.subtitle_parts']).toHaveLength(2);
    expect(two.got[0].label).toBe('part 1; part 5');
    const held = besideWaiting(choose([], 'auto', 'off'), [part(5, { 'captions.subtitles': 'on' })]);
    expect(held.got[0].profile!['captions.subtitles']).toBe('off');
    expect(besideWaiting([part(1)], choose([], 'auto', 'off')).old).toEqual([]);
  });
  it('does not call a wide video with a subtitle file one without captions', () => {
    const f = { ...wide, 'captions.subtitles': 'auto', 'captions.burn': false };
    expect(sayFacts(f)).not.toContain('captions');
    expect(sayWhat(f).find((r) => r.key === 'captions.burn')?.value).toBe('in its Shorts, and as a file');
    expect(sayFacts({ ...f, 'captions.subtitles': 'off' })).toBe('No captions');
  });
});
