import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import SaveProfile from '../../../src/components/SaveProfile.svelte';
import { app } from '../../../src/lib/app.svelte';
import type { ProfileDraft } from '../../../src/lib/profileStyle';

afterEach(() => { vi.restoreAllMocks(); });

it('names what was taken back when a profile is saved further, an emptied answer among it', async () => {
  const save = vi.spyOn(app.client, 'profileSave').mockResolvedValue({ name: 'mine' } as never);
  vi.spyOn(app, 'caps', 'get').mockReturnValue({ style_rules: true } as never);
  const draft = (answers: ProfileDraft['answers'], set: ProfileDraft['set']): ProfileDraft => ({ answers: { name: 'Mine', ...answers }, set });
  const was = draft({ render_fps: 50, brand_font_family: 'Inter' }, { 'moves.style': 'off', 'captions.size': 0.06 });
  render(SaveProfile, { draft: draft({ brand_font_family: '' }, { 'captions.size': 0.07 }), was: { name: 'mine', draft: was }, builtIn: [], existing: ['mine'], onclose: vi.fn(), onsaved: vi.fn() });
  await fireEvent.click(screen.getByRole('button', { name: 'Replace' }));
  await waitFor(() => expect(save).toHaveBeenCalled());
  expect([...save.mock.calls[0][3]!].sort()).toEqual(['brand_values.font', 'moves.style', 'render.fps']);
});
