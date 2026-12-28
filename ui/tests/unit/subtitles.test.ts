import { fireEvent, render } from '@testing-library/svelte';
import ShapePanel from '../../src/components/ShapePanel.svelte';
import { Session } from '../../src/lib/session.svelte';
import { describe, expect, it } from 'vitest';
import { besideWaiting, choose, legacyCaptions, subtitlesOf, SUBTITLES_ID, waiting, withSubtitles } from '../../src/lib/subtitles';
import { changesFrom, withChanges } from '../../src/lib/changes';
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
    const panel = render(ShapePanel, { s, pack: { subtitles: 'off', legacy_captions: legacy } });
    await fireEvent.click(panel.getByRole('button', { name: 'Look' }));
    expect(panel.getByText(legacy === 'shorts' ? 'Subtitles in Shorts only.' : 'No subtitles or subtitle files.')).toBeVisible();
    await fireEvent.click(panel.getByRole('radio', { name: 'Off' }));
    expect(s.feedbackFile().profile).toEqual({ 'captions.subtitles': 'off' });
    panel.unmount();
  });
  it('does not call a wide video with a subtitle file one without captions', () => {
    const f = { ...wide, 'captions.subtitles': 'auto', 'captions.burn': false };
    expect(sayFacts(f)).not.toContain('captions');
    expect(sayWhat(f).find((r) => r.key === 'captions.burn')?.value).toBe('in Shorts only');
    expect(sayFacts({ ...f, 'captions.subtitles': 'off' })).toBe('No captions');
  });
});

it.each(['captions.mode', 'captions.burn'])('replaces pending subtitles with %s in either order', (key) => {
  const next = { [key]: key === 'captions.mode' ? 'off' : false };
  const choice = choose([], 'auto', 'on');
  const change = { id: 'profile:' + key, label: 'Off', profile: next };
  expect(besideWaiting(choice, [change]).old).toEqual([]);
  expect(choose([change], 'auto', 'on')).toEqual(choice);
  expect(withChanges({ decisions: [], profile: choice[0].profile } as never, [change]).profile).toEqual(next);
});

it('keeps accepted style notes when Studio reopens a draft', async () => {
  const { withWritten } = await import('../../src/lib/profileStyle');
  const draft = { answers: {}, set: { 'captions.subtitles': 'on' } };
  expect(withWritten(draft, { 'captions.mode': 'off' }).set).toEqual({ 'captions.mode': 'off' });
});

it('keeps the size from a pending change when replacing its subtitle choice', () => {
  const old = { id: 'profile:captions.mode', label: 'Look', profile: { 'captions.mode': 'off', 'captions.size': 0.06 } };
  const changes = choose([old], 'auto', 'on');
  expect(withChanges({ decisions: [] } as never, changes).profile).toEqual({ 'captions.size': 0.06, 'captions.subtitles': 'on' });
});
