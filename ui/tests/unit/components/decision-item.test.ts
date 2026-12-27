import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import DecisionItem from '../../../src/components/DecisionItem.svelte';
import { app } from '../../../src/lib/app.svelte';
import { Session } from '../../../src/lib/session.svelte';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it.each(['music', 'move'])('Use stages one exact %s choice that Undo removes', async kind => {
  const s = new Session('take', 'profile');
  const parse = vi.spyOn(app.client, 'parseDirection');
  const music = kind === 'music';
  const d = { id: kind + ':abcdef1234', kind: music ? 'sound' as const : 'move' as const, rev: 'a', label: 'Choice',
    t0: 0, t1: 1, text: 'Choice', stale: false, votable: true };
  const rejected = [music ? { label: 'Warm keys', track: 'warm-keys' } : { label: 'No zoom', scale: 1 }, { label: 'Unavailable' }];
  const a = { id: 'd1', choice: 'Choice', why: 'Reason', confidence: 0.8, t: 1, decision: d.id, stage: null, rejected };
  render(DecisionItem, { s, d, a, onvote: () => {} });
  if (music) {
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
    await fireEvent.click(screen.getByRole('button', { name: 'Listen' }));
    expect(play).toHaveBeenCalledOnce();
    expect(s.changes).toHaveLength(0);
  }
  await fireEvent.click(screen.getByRole('button', { name: 'Use this instead' }));
  expect(parse).not.toHaveBeenCalled();
  expect(s.changes).toHaveLength(1);
  expect(s.feedbackFile()).toMatchObject(music ? { profile: { 'sound.music': 'warm-keys' } } : { decisions: [{ id: d.id, action: 'reject' }] });
  s.undo();
  expect(s.changes).toHaveLength(0);
  expect(s.canUndo).toBe(false);
});
