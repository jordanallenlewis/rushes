import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AiChoice from '../../../src/components/AiChoice.svelte';
import SaveProfile from '../../../src/components/SaveProfile.svelte';
import { app } from '../../../src/lib/app.svelte';
import type { AiServices } from '../../../src/lib/types';

const services = (o: Partial<AiServices> = {}): AiServices => ({
  profile: 'mine', provider: 'auto', own: false, here: false, can_choose: true, agent_terms_issue: 589, agents: [],
  none: { sends: 'nothing', in_use: false },
  local: { url: 'http://127.0.0.1:8080', model: 'm', why: '', sends: 'text', in_use: true },
  providers: [{ id: 'openai', label: 'OpenAI API', sends: 'text', key_env: 'OPENAI_API_KEY', key_set: true, installed: true, install: null, model: null, in_use: false }],
  ...o,
});

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe('an AI service for one profile (#1031)', () => {
  it('saves the choice in the profile and never for all profiles', async () => {
    vi.spyOn(app.client, 'aiServices').mockResolvedValue(services());
    const all = vi.spyOn(app.client, 'aiChoose');
    const one = vi.spyOn(app.client, 'aiChooseFor').mockResolvedValue({ service: 'none', off_too: ['child'] });
    const toast = vi.spyOn(app, 'toast').mockImplementation(() => undefined as never);
    render(AiChoice, { profile: 'mine' });
    await fireEvent.click(await screen.findByRole('button', { name: 'Use this: No AI' }));
    expect(one).toHaveBeenCalledWith('mine', 'none', undefined);
    await waitFor(() => expect(toast).toHaveBeenCalledWith('info', expect.stringContaining('Child too'), expect.anything()));
    await fireEvent.click(screen.getByRole('switch', { name: 'Use Local model server' })); // the one in use: off
    expect(one).toHaveBeenLastCalledWith('mine', 'none', undefined);
    await fireEvent.click(screen.getByRole('switch', { name: 'Use OpenAI API' }));
    await fireEvent.input(screen.getByLabelText('Model name'), { target: { value: 'm1' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Use OpenAI API' }));
    await waitFor(() => expect(one).toHaveBeenLastCalledWith('mine', 'openai', 'm1'));
    expect(all).not.toHaveBeenCalled();
  });

  it('can say No AI for good while it is off for all, and follow the settings again', async () => {
    const off = { provider: 'none', none: { sends: 'nothing' as const, in_use: true }, local: { ...services().local, in_use: false } };
    const get = vi.spyOn(app.client, 'aiServices').mockResolvedValue(services(off));
    const one = vi.spyOn(app.client, 'aiChooseFor').mockResolvedValue({ service: 'none' });
    render(AiChoice, { profile: 'mine' });
    const keep = await screen.findByRole('button', { name: 'Keep AI off: No AI' });
    expect(screen.queryByRole('button', { name: 'Follow the settings' })).toBeNull();
    get.mockResolvedValue(services({ ...off, own: true, here: true }));
    await fireEvent.click(keep);
    expect(one).toHaveBeenCalledWith('mine', 'none', undefined);
    await fireEvent.click(await screen.findByRole('button', { name: 'Follow the settings' }));
    expect(one).toHaveBeenLastCalledWith('mine', 'inherit', undefined);
  });

  it('says at each switch whom it is for', async () => {
    const get = vi.spyOn(app.client, 'aiServices').mockResolvedValue(services({ can_choose: false, routing: { mode: '', frames: false, services: [], pins: {}, jobs: [], available: [] } }));
    render(AiChoice);
    await screen.findByText('In use for all profiles');
    expect(get).toHaveBeenCalledWith(undefined);
    expect(screen.getByRole('switch', { name: 'Allow frames' })).toHaveAccessibleDescription(/all profiles/i);
    for (const s of screen.getAllByRole('switch').filter((x) => x.getAttribute('aria-label')?.startsWith('Use '))) expect(s).toHaveAccessibleDescription('All profiles');
    cleanup();
    vi.spyOn(app.client, 'aiServices').mockResolvedValue(services());
    render(AiChoice, { profile: 'mine' });
    await screen.findByText('In use for Mine');
    for (const s of screen.getAllByRole('switch')) expect(s).toHaveAccessibleDescription('This profile only');
  });

  it('tells the server which profile a copy is made from', async () => {
    const save = vi.spyOn(app.client, 'profileSave').mockResolvedValue({ name: 'other', path: '' });
    render(SaveProfile, { draft: { answers: { name: 'Mine' }, set: {} }, from: 'mine', builtIn: [], existing: ['mine', 'taken'], onclose: () => undefined, onsaved: () => undefined });
    await fireEvent.input(screen.getByLabelText('Name'), { target: { value: 'Other' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(save).toHaveBeenLastCalledWith(expect.anything(), false, {}, 'mine');
    await fireEvent.input(screen.getByLabelText('Name'), { target: { value: 'Taken' } });
    await fireEvent.click(await screen.findByRole('button', { name: 'Replace' }));
    expect(save).toHaveBeenLastCalledWith(expect.anything(), true, {}, 'mine');
    await fireEvent.input(screen.getByLabelText('Name'), { target: { value: 'Mine' } });
    await fireEvent.click(await screen.findByRole('button', { name: 'Replace' }));
    expect(save).toHaveBeenLastCalledWith(expect.anything(), true, {}, undefined);
  });
});
