import { expect, it } from 'vitest';
import { ApiError } from '../../src/lib/api';
import { profileProblem } from '../../src/lib/session.svelte';

const refused = (message: string, fix = '', file: string | null = null) =>
  new ApiError(400, { rushes_json: 1, command: 'status', ok: false, data: {}, error: { kind: 'profile_invalid', message, fix, file }, warnings: [] });

it('names the brand file that is missing and what to do', () => {
  const fix = 'Put brand.toml back in /profiles, or change the brand line in /profiles/show.toml.';
  const p = profileProblem('show', refused('the brand file brand.toml is missing from /profiles; the style show.toml uses it', fix, '/profiles/brand.toml'));
  expect(p).toEqual({ title: 'The brand file brand.toml is missing', text: `The style show uses it. ${fix}` });
  expect(profileProblem('show', refused('', fix, 'C:\\profiles\\brand.toml')).title).toBe('The brand file brand.toml is missing');
});

it('says "No style called" only when that style is not there', () => {
  expect(profileProblem('show', refused("no style named 'show'. Available: podcast")).title).toBe('No style called show');
  expect(profileProblem('hub:me/warm', refused('the shared style me/warm is not on this computer (a run never downloads one)')).title).toBe('No style called hub:me/warm');
  // a server from before the word changed
  expect(profileProblem('show', refused("no profile named 'show'. Available: podcast")).title).toBe('No style called show'); // style_word: the old name
  const parent = refused("no style named 'warm'. Available: podcast");
  expect(profileProblem('show', parent)).toEqual({ title: 'The style show cannot be used', text: parent.message });
  expect(profileProblem('show', refused('show.toml: invalid TOML')).text).toBe('show.toml: invalid TOML');
});
