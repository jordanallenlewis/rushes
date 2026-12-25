import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import KeepStyle from '../../../src/components/KeepStyle.svelte';
import type { KeepAnswer, KeepBody, KeepQuestion, KeepResult } from '../../../src/lib/types';

const row = (key: string, label: string, was: string, now: string, answer: KeepAnswer | null = null) => ({ key, label, was, now, why: 'You set this while editing', current: 0, proposed: 1, answer });
const question = (over: Partial<KeepQuestion> = {}): KeepQuestion => ({
  profile: 'mine', own: true, copy_name: 'my-mine', accepted: true, answered: false, ask: true, rev: 'r1',
  rows: [row('captions.position', 'Caption height on the frame', '88 %', '70 %'), row('sound.music', 'Music', 'auto', 'none')],
  blocked_by_lock: [], picture: false, ...over,
});
const result = (over: Partial<KeepResult> = {}): KeepResult => ({ profile: 'mine', file: 'mine.toml', written: ['captions.position'], undo: 3, answers: {}, ...over });

function client(q = question(), r = result()) {
  return {
    keep: vi.fn(async (_take: string, _profile: string) => q),
    keepAnswer: vi.fn(async (_take: string, _profile: string, _body: KeepBody) => r),
    keepPicture: (_t: string, _p: string, view: string) => `${view}.png`,
    restoreProfile: vi.fn(async (_profile: string, _n: number) => ({})),
  };
}
const show = (c: ReturnType<typeof client>, over = {}) => render(KeepStyle, { take: 'a', profile: 'mine', client: c, accepted: true, ...over });
const pick = (label: string, choice: string) => fireEvent.click(within(screen.getByRole('group', { name: label })).getByRole('radio', { name: choice }));

describe('KeepStyle', () => {
  afterEach(cleanup);

  it('asks nothing before the video is accepted, or when nothing is worth keeping', async () => {
    const c = client();
    show(c, { accepted: false });
    expect(c.keep).not.toHaveBeenCalled();
    cleanup();
    const empty = client(question({ rows: [], ask: false }));
    const { container } = show(empty);
    await waitFor(() => expect(empty.keep).toHaveBeenCalledWith('a', 'mine'));
    expect(container.textContent?.trim()).toBe('');
  });

  it('asks per choice, with nothing chosen beforehand and nothing sent without an answer', async () => {
    const c = client();
    show(c);
    expect(await screen.findByRole('heading', { name: 'Keep any of this for your next video?' })).toBeVisible();
    const radios = screen.getAllByRole('radio') as HTMLInputElement[];
    expect(radios).toHaveLength(6);
    expect(radios.some((r) => r.checked)).toBe(false);
    expect(screen.getByRole('button', { name: 'Save answers' })).toBeDisabled();
    expect(screen.queryByText('cut.max_pause')).toBeNull();
  });

  it('sends the answers and offers one click back', async () => {
    const c = client();
    show(c);
    await screen.findByRole('heading');
    await pick('Caption height on the frame', 'Every video');
    await pick('Music', 'Only this video');
    await fireEvent.click(screen.getByRole('button', { name: 'Keep 1' }));
    await waitFor(() => expect(c.keepAnswer).toHaveBeenCalledWith('a', 'mine', { rev: 'r1', answers: { 'captions.position': 'always', 'sound.music': 'video' } }));
    expect(await screen.findByRole('status')).toHaveTextContent('Saved to mine.');
    await waitFor(() => expect(screen.getByRole('status')).toHaveFocus());
    await fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(c.restoreProfile).toHaveBeenCalledWith('mine', 3));
    expect(await screen.findByText('mine is back to how it was.')).toBeVisible();
  });

  it('saves a new profile under a name', async () => {
    const c = client();
    show(c);
    await screen.findByRole('heading');
    expect(screen.queryByLabelText('Save to')).toBeNull(); // where to save is asked only once there is something to save
    await pick('Music', 'Every video');
    await fireEvent.change(screen.getByLabelText('Save to'), { target: { value: screen.getByRole<HTMLOptionElement>('option', { name: 'a new profile' }).value } });
    await fireEvent.input(await screen.findByLabelText('Name'), { target: { value: 'My clips' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Keep 1' }));
    await waitFor(() => expect(c.keepAnswer.mock.calls[0][2]).toMatchObject({ name: 'My clips' }));
  });

  it('never offers to change a built-in profile, only a copy', async () => {
    const c = client(question({ own: false, copy_name: 'my-talking-head' }), result({ profile: 'my-talking-head', undo: null }));
    show(c, { profile: 'talking-head' });
    await screen.findByRole('heading');
    await pick('Music', 'Every video');
    expect(screen.queryByLabelText('Save to')).toBeNull();
    expect(screen.getByLabelText('Name')).toHaveValue('my-talking-head');
    expect(screen.getByText(/built in and stays as it is/)).toBeVisible();
    await fireEvent.click(screen.getByRole('button', { name: 'Keep 1' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Saved as my-talking-head.');
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
  });

  it('closes without saving and can be opened again', async () => {
    const c = client();
    show(c);
    await screen.findByRole('heading');
    await fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(c.keepAnswer).toHaveBeenCalledWith('a', 'mine', { close: true }));
    const again = await screen.findByRole('button', { name: 'Look again' });
    await waitFor(() => expect(again).toHaveFocus());
    expect(screen.queryByRole('heading')).toBeNull();
    await fireEvent.click(again);
    await waitFor(() => expect(screen.getByRole('heading')).toHaveFocus());
    await fireEvent.click(screen.getByRole('button', { name: 'Close' })); // already closed for this video: no second answer
    expect(c.keepAnswer).toHaveBeenCalledTimes(1);
  });

  it('was answered before: stays closed, and shows the earlier answer when opened', async () => {
    const c = client(question({ ask: false, answered: true, rows: [row('sound.music', 'Music', 'auto', 'none', 'video')] }));
    show(c);
    await fireEvent.click(await screen.findByRole('button', { name: 'Look again' }));
    expect(screen.getByRole('radio', { name: 'Only this video' })).toBeChecked();
  });

  it('says why an answer was refused and keeps the choices open', async () => {
    const c = client();
    c.keepAnswer.mockRejectedValueOnce(new Error('there is already a profile named mine'));
    show(c);
    await screen.findByRole('heading');
    await pick('Music', 'Every video');
    await fireEvent.click(screen.getByRole('button', { name: 'Keep 1' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('there is already a profile named mine');
    await waitFor(() => expect(c.keep).toHaveBeenCalledTimes(2));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.getByRole('heading')).toBeVisible();
    expect(screen.getByRole('radio', { name: 'Every video', checked: true })).toBeChecked();
  });

  it('shows one scene before and after only when there is a picture', async () => {
    show(client(question({ picture: true })));
    const before = await screen.findByAltText('The scene before your changes');
    expect(screen.queryByAltText('The same scene with your changes')).toBeNull();
    await fireEvent.load(before);
    await fireEvent.error(await screen.findByAltText('The same scene with your changes'));
    expect(screen.queryByAltText('The scene before your changes')).toBeNull();
  });

  it('on the other pages only points to the question, and only while it waits', async () => {
    const onopen = vi.fn();
    show(client(), { brief: true, onopen });
    await fireEvent.click(await screen.findByRole('button', { name: 'Choose' }));
    expect(onopen).toHaveBeenCalled();
    expect(screen.queryByRole('radio')).toBeNull();
    cleanup();
    const c = client(question({ ask: false }));
    const { container } = show(c, { brief: true });
    await waitFor(() => expect(c.keep).toHaveBeenCalled());
    expect(container.textContent?.trim()).toBe('');
  });

  const said = { ...row('captions.size', 'Caption size', '80 px', '64 px'), says: 'Captions 64 px high instead of 80', why: 'You made this change in 3 of 4 videos with this style', conflicts: [{ kind: 'rule' as const, says: 'Replaces your rule “Captions 80 px high” (changed by you, 2026-12-01).' }] };

  it('says each choice as one sentence, for this video or every video, with the older rule it replaces', async () => {
    show(client(question({ rows: [said], locked: [{ key: 'sound.music', label: 'Music', says: 'No music instead of music' }] })));
    const one = within(await screen.findByRole('group', { name: 'Captions 64 px high instead of 80' }));
    expect(one.getAllByRole('radio').map((r) => r.parentElement?.textContent?.trim())).toEqual(['Every video', 'Only this video', 'Ask me again']);
    expect(one.getByText(/Replaces your rule “Captions 80 px high”/)).toBeVisible();
    expect(one.getByText('You made this change in 3 of 4 videos with this style')).toBeVisible();
    expect(screen.getByText(/No music instead of music: not offered, because Music is locked in mine/)).toBeVisible();
  });

  it('can be opened from a quiet line before the video is signed off, and never opens by itself then', async () => {
    const c = client(question({ accepted: false, ask: false }));
    show(c, { accepted: false, finished: true });
    await fireEvent.click(await screen.findByRole('button', { name: 'Look again' }));
    expect(await screen.findByRole('heading', { name: 'Keep any of this for your next video?' })).toBeVisible();
    cleanup();
    const other = client();
    show(other, { accepted: false, finished: true, brief: true });
    expect(other.keep).not.toHaveBeenCalled();
  });

  it('takes back exactly what it saved, not the whole profile', async () => {
    const c = { ...client(), changeRules: vi.fn(async () => ({ profile: 'mine', own: true, notes: '', rules: [], saved: { 'captions.position': 0.88 } })) };
    const onwrote = vi.fn(); const onrules = vi.fn();
    show(c, { rules: true, onwrote, onrules });
    await screen.findByRole('heading');
    await pick('Caption height on the frame', 'Every video');
    await fireEvent.click(screen.getByRole('button', { name: 'Keep 1' }));
    await fireEvent.click(await screen.findByRole('button', { name: 'See your rules' }));
    expect(onrules).toHaveBeenCalledWith('mine');
    expect(onwrote).toHaveBeenLastCalledWith('mine', { 'captions.position': 1 });
    await fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(c.changeRules).toHaveBeenCalledWith('mine', { undo: ['captions.position'] }));
    expect(c.restoreProfile).not.toHaveBeenCalled();
    expect(onwrote).toHaveBeenLastCalledWith('mine', { 'captions.position': 0.88 });
  });

  it('names a locked choice also when there is nothing else to keep', async () => {
    show(client(question({ rows: [], ask: false, locked: [{ key: 'sound.music', label: 'Music', says: 'No music instead of music' }] })));
    expect(await screen.findByTestId('keep-closed')).toHaveTextContent('No music instead of music: not offered for your style, because it is locked in mine.');
  });
});
