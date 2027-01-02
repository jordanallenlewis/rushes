import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import sample from '../../../mock/fixtures/root/sample-take/_rushes/talking-head/work/draft/review.json';
import DecisionItem from '../../../src/components/DecisionItem.svelte';
import { applies, changesFrom } from '../../../src/lib/changes';
import { decisions } from '../../../src/lib/reviewModel';
import { Session } from '../../../src/lib/session.svelte';
import type { ReviewPack } from '../../../src/lib/types';

const pack = sample as unknown as ReviewPack;
const d = decisions(pack).find((item) => item.kind === 'caption')!;

afterEach(cleanup);

it('explains how to flag caption timing without offering frame adjustments', () => {
  const s = new Session('take', 'profile');
  render(DecisionItem, { s, pack, d, onvote: vi.fn() });
  expect(screen.queryAllByRole('button', { name: /frame/i })).toHaveLength(0);
  expect(screen.getByText(/can’t change caption timing.*Add note/i)).toBeVisible();
  expect(s.fb.dirty).toBe(false);
});

it('keeps an old timing note separate from a caption text correction', async () => {
  const s = new Session('take', 'profile');
  const notes = [{ t: d.t0, text: '[proposed] move caption +0.03 s' }];
  s.changes = changesFrom({ notes });
  render(DecisionItem, { s, pack, d, onvote: vi.fn() });
  expect(s.changes.filter(applies)).toHaveLength(0);
  const field = screen.getByRole('textbox', { name: 'Caption' });
  await fireEvent.input(field, { target: { value: 'Welcome' } });
  await fireEvent.keyDown(field, { key: 'Enter' });
  expect(s.feedbackFile().decisions).toMatchObject([{ id: d.id, rev: d.rev, action: 'change', text: 'Welcome' }]);
  expect(s.feedbackFile().notes).toEqual(notes);
});
