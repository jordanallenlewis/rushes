import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { app } from '../../src/lib/app.svelte';
import { Client } from '../../src/lib/api';
import ModelHub from '../../src/components/ModelHub.svelte';
import type { HubResult, HubStatus, HubTarget } from '../../src/lib/localModels';

const here: HubTarget = { computer: 'local', where: 'Here', backend: 'cpu', ram: 1e9, graphics: 0, free_after: 2e9, can_install: true, mark: 'Should fit, not tested', reason: '' };
const result: HubResult = {
  job: 'face', repo: 'person/model', author: 'person', exporter: 'team', name: 'Face model', licence: 'MIT', gated: true, approval: 'approval',
  revision: 'a'.repeat(40), model: 'face', card: '', size: 1234, files: [{ name: 'face.onnx', size: 1234, sha256: 'b'.repeat(64) }],
  targets: [here, { ...here, computer: 'peer', where: 'Desk', can_install: false, mark: 'Will not run here', reason: 'Needs 8 GB.' }],
};
const signin = { state: 'signin', id: 'run', repo: result.repo, computer: 'local', active: true, message: 'Access needed.' };
const initialCaps = app.caps;

beforeEach(() => {
  app.caps = { ...initialCaps, local_models: true };
  if (!HTMLDialogElement.prototype.showModal) {
    HTMLDialogElement.prototype.showModal = function() { this.setAttribute('open', ''); };
    HTMLDialogElement.prototype.close = function() { this.removeAttribute('open'); this.dispatchEvent(new Event('close')); };
  }
});

afterEach(() => { cleanup(); app.caps = initialCaps; vi.restoreAllMocks(); });
const btn = (name: string) => screen.findByRole('button', { name });
const click = async (name: string) => fireEvent.click(await btn(name));

function mount(status: HubStatus = { state: 'idle', message: '' }) {
  const send = vi.spyOn(app.client, 'hubModel').mockResolvedValue(status);
  const pass = vi.fn(async () => {});
  const { component } = render(ModelHub, { profile: 'talk', rows: [], locked: false, onpass: pass, onbusy: vi.fn() });
  return { send, pass, component };
}

it('pages anonymous job results and requires the selected files and licence before trying them', async () => {
  const { component, send, pass } = mount();
  const search = vi.spyOn(app.client, 'searchModels')
    .mockResolvedValueOnce({ results: [], cursor: 'next', message: 'No matches on this page.' })
    .mockResolvedValueOnce({ results: [result], cursor: '', message: '' });
  component.browse('face');
  await click('More results');
  expect(search).toHaveBeenLastCalledWith('talk', 'face', '', 'next');
  expect(await btn('Review on Desk')).toBeDisabled();
  expect(screen.getByText(/By person/)).toHaveTextContent('Exported by team · MIT');
  await click('Review download');
  expect(await btn('Install and try')).toBeDisabled();
  expect(screen.getByText(result.revision)).toBeInTheDocument();
  expect(screen.getByText(/SHA-256/)).toHaveTextContent('b'.repeat(64));
  await fireEvent.click(screen.getByRole('checkbox'));
  send.mockResolvedValueOnce({ state: 'passed', message: 'Passed.' });
  await click('Install and try');
  expect(send).toHaveBeenLastCalledWith('talk', { action: 'install', job: 'face', repo: result.repo, computer: 'local',
    model: 'face', revision: result.revision, approval: result.approval });
  await waitFor(() => expect(pass).toHaveBeenCalledOnce());
});

it('requires a fresh review on the destination', async () => {
  const { send } = mount({ ...signin, state: 'review', review: result });
  await click('Review');
  expect(await btn('Allow this download')).toBeDisabled();
  await fireEvent.click(screen.getByRole('checkbox'));
  await click('Allow this download');
  expect(send).toHaveBeenLastCalledWith('talk', { action: 'allow', id: 'run', approval: result.approval });
});

it('hides unregistered browser sign-in and clears an unsaved pasted token even on error', async () => {
  const { send } = mount(signin);
  await click('Show details');
  expect(screen.queryByText('Sign in with Hugging Face')).toBeNull();
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.getByRole('link')).toHaveAttribute('href', 'https://huggingface.co/settings/tokens/new?tokenType=fineGrained');
  const input = screen.getByLabelText('Hugging Face access token');
  expect(input).toHaveAttribute('type', 'password');
  expect(input).toHaveAttribute('autocomplete', 'off');
  const value = 'not a credential';
  await fireEvent.input(input, { target: { value } });
  send.mockRejectedValueOnce(new Error(value));
  await click('Use token');
  expect(input).toHaveValue('');
  const action = send.mock.lastCall?.[1];
  expect(action?.action === 'token' && action.token === value && action.save === false).toBe(true);
  expect(await screen.findByRole('alert')).not.toHaveTextContent(value);
});

it('submits credentials only in the local POST body and refuses redirects', async () => {
  const request = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ ok: true, data: signin })));
  const client = new Client({ base: location.href, fetch: request });
  await client.hubModel('talk', { action: 'token', token: 'placeholder', id: 'run', save: false });
  const [url, options] = request.mock.calls[0];
  expect(new URL(String(url)).origin).toBe(location.origin);
  expect(String(url)).toMatch(/\/api\/local-models\/hub$/);
  expect(options?.method).toBe('POST');
  expect(options?.redirect).toBe('error');
  expect(JSON.stringify(options?.headers)).not.toContain('placeholder');
  expect(JSON.parse(String(options?.body)).token === 'placeholder').toBe(true);
});

it('requires an explicit choice to read a local login and to save it', async () => {
  const { send } = mount({ ...signin, store_available: true });
  await click('Show details');
  expect(send).toHaveBeenCalledExactlyOnceWith('talk', { action: 'status' });
  const save = screen.getByRole('checkbox');
  expect(save).not.toBeChecked();
  await fireEvent.click(save);
  const local = await btn('Use my local Hugging Face sign-in');
  expect(local.querySelector('img[data-product="huggingface"]')).toHaveAttribute('alt', '');
  await fireEvent.click(local);
  expect(send).toHaveBeenLastCalledWith('talk', { action: 'local', id: 'run', save: true });
});

it('can sign out when there is no download', async () => {
  const { send } = mount({ state: 'idle', signed_in: true, message: '' });
  await click('Sign out of Hugging Face');
  expect(send).toHaveBeenLastCalledWith('talk', { action: 'signout' });
});

it('uses the registered browser flow, then checks terms on return', async () => {
  const { send } = mount({ ...signin, browser: true });
  await click('Show details');
  send.mockResolvedValue({ ...signin, state: 'terms' });
  await click('Sign in with Hugging Face');
  expect(send).toHaveBeenLastCalledWith('talk', { action: 'browser', id: 'run', save: false });
  expect(await screen.findByRole('link')).toHaveAttribute('href', 'https://huggingface.co/' + result.repo);
  await fireEvent.focus(window);
  expect(send).toHaveBeenLastCalledWith('talk', { action: 'check', id: 'run' });
});

it('never asks for a token on behalf of a peer and sends only a device request after consent', async () => {
  const { send } = mount({ ...signin, computer: 'peer', where: 'Desk', browser: true, store_available: true });
  await click('Show details');
  const modal = within(await screen.findByRole('dialog'));
  expect(modal.queryByLabelText('Hugging Face access token')).toBeNull();
  expect(modal.queryByRole('checkbox')).toBeNull();
  expect(send).toHaveBeenCalledExactlyOnceWith('talk', { action: 'status' });
  const verification_uri = 'https://huggingface.co/oauth/device';
  send.mockResolvedValueOnce({ ...signin, computer: 'peer', where: 'Desk', state: 'device', verification_uri, user_code: 'EXAMPLE' });
  await click('Allow sign-in on Desk');
  expect(send).toHaveBeenLastCalledWith('talk', { action: 'device', id: 'run' });
  expect(await modal.findByRole('link')).toHaveAttribute('href', verification_uri);
  expect(modal.getByText('EXAMPLE')).toBeInTheDocument();
});
