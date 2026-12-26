import { shell } from '../../../src/lib/shell.svelte';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import { PROFILE_QUESTIONS, profileExplain } from '../../../mock/profile-builder.mjs';
import { app, parseHash } from '../../../src/lib/app.svelte';
import Profiles from '../../../src/views/Profiles.svelte';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('shows inherited custom values and releases their overrides when a preset is chosen', async () => {
  app.route = parseHash('#/profiles/short-vertical');
  app.caps.profile_keys = true;
  vi.spyOn(app, 'go').mockImplementation((route) => { app.route = { ...app.route, ...route }; });
  vi.spyOn(app.client, 'profiles').mockResolvedValue([]);
  vi.spyOn(app.client, 'profileQuestions').mockResolvedValue(PROFILE_QUESTIONS);
  vi.spyOn(app.client, 'profileExplain').mockResolvedValue(profileExplain('short-vertical'));
  const draft = vi.spyOn(app.client, 'profileDraft').mockResolvedValue({ toml: '', errors: [] });
  render(Profiles);
  await fireEvent.click(await screen.findByRole('button', { name: 'Duplicate to edit' }));
  await waitFor(() => expect(draft).toHaveBeenCalledWith(
    expect.objectContaining({ caption_style: 'highlight', render_height: 1920 }),
    expect.objectContaining({ 'captions.position': 0.708, 'cut.max_pause': 0.45 }),
  ));
  const position = screen.getByLabelText('Caption position');
  const pace = screen.getByLabelText('Pacing', { selector: 'select' });
  expect(position).toHaveDisplayValue('Custom (0.708)');
  expect(pace).toHaveDisplayValue('Custom');
  await fireEvent.change(position, { target: { value: 'bottom' } });
  await fireEvent.change(pace, { target: { value: 'natural' } });
  await waitFor(() => expect(draft).toHaveBeenLastCalledWith(
    expect.objectContaining({ caption_position: 'bottom', pacing: 'natural' }), {},
  ));
});

it('opens a choice in the saved profile and updates its summary after saving', async () => {
  app.route = parseHash('#/profiles/harbour');
  app.caps.ai_services = true;
  shell.setInspector(true, 'profiles');
  vi.spyOn(app.client, 'profiles').mockResolvedValue([{ name: 'harbour', description: '' }]);
  vi.spyOn(app.client, 'profileQuestions').mockResolvedValue(PROFILE_QUESTIONS);
  let off = false;
  vi.spyOn(app.client, 'aiServices').mockImplementation(async (profile) => ({
    profile: profile!, own: off, provider: off ? 'none' : 'auto',
    none: { sends: 'nothing', in_use: off },
    local: { url: 'local', model: 'm', why: '', sends: 'text', in_use: !off },
    agents: [], providers: [], agent_terms_issue: 589,
  }));
  const save = vi.spyOn(app.client, 'aiChoose').mockImplementation(async (service) => {
    off = service === 'none';
    return { service };
  });
  render(Profiles);
  await fireEvent.click(await screen.findByRole('button', { name: /services for this profile/i }));
  await fireEvent.click(await screen.findByRole('switch', { name: 'Use Local model server' }));
  expect(save).toHaveBeenCalledWith('none', undefined, undefined, 'harbour');
  await waitFor(() => expect(screen.getByTestId('profile-ai')).toHaveTextContent('Sends nothing'));
  expect(app.route.view).toBe('profiles');
});

it.each(['vlog', 'news-explainer', 'voiceover-essay'])('keeps %s selected after cancelling a copy for services', async (name) => {
  app.route = parseHash(`#/profiles/${name}`);
  Object.assign(app.caps, { ai_services: true, profile_keys: false });
  shell.setInspector(true, 'profiles');
  vi.spyOn(app, 'go').mockImplementation((route) => { app.route = { ...app.route, ...route }; });
  vi.spyOn(app.client, 'profiles').mockResolvedValue([{ name, description: '' }]);
  vi.spyOn(app.client, 'profileQuestions').mockResolvedValue(PROFILE_QUESTIONS);
  vi.spyOn(app.client, 'aiServices').mockResolvedValue({
    profile: name, own: false, provider: 'none', none: { sends: 'nothing', in_use: true },
    local: { url: null, model: null, why: '', sends: 'text', in_use: false },
    agents: [], providers: [], agent_terms_issue: 589,
  });
  render(Profiles);
  await fireEvent.click(await screen.findByRole('button', { name: /services for this profile/i }));
  await fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
  expect(app.route.section).toBe(name);
});

it('ignores a slow summary or service check after turning a profile off', async () => {
  app.route = parseHash('#/profiles/slow');
  app.caps.ai_services = true;
  shell.setInspector(true, 'profiles');
  vi.spyOn(app.client, 'profiles').mockResolvedValue([{ name: 'slow', description: '' }]);
  vi.spyOn(app.client, 'profileQuestions').mockResolvedValue(PROFILE_QUESTIONS);
  const local: Awaited<ReturnType<typeof app.client.aiServices>> = {
    profile: 'slow', own: false, provider: 'auto', none: { sends: 'nothing', in_use: false },
    local: { url: 'local', model: 'm', why: '', sends: 'text', in_use: true },
    agents: [], providers: [], agent_terms_issue: 589,
  };
  const delayed: (() => void)[] = [];
  const slow = () => new Promise<typeof local>(resolve => delayed.push(() => resolve(local)));
  vi.spyOn(app.client, 'aiServices').mockImplementationOnce(slow).mockResolvedValueOnce(local)
    .mockImplementationOnce(slow).mockResolvedValue({
      ...local, own: true, provider: 'none', none: { ...local.none, in_use: true }, local: { ...local.local, in_use: false },
    });
  vi.spyOn(app.client, 'aiChoose').mockResolvedValue({ service: 'none' });
  render(Profiles);
  await fireEvent.click(await screen.findByRole('tab', { name: 'Services' }));
  await fireEvent.click(await screen.findByRole('button', { name: 'Check again' }));
  const button = screen.getByRole('switch', { name: 'Use Local model server' });
  await fireEvent.click(button);
  await waitFor(() => expect(button).toHaveAttribute('aria-checked', 'false'));
  for (const resolve of delayed) resolve();
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(button).toHaveAttribute('aria-checked', 'false');
  expect(screen.getByTestId('profile-ai')).toHaveTextContent('Sends nothing');
});
