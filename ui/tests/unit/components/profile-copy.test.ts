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
