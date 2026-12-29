import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import Account from '../../../src/components/Account.svelte';
import { app } from '../../../src/lib/app.svelte';
import { ApiError } from '../../../src/lib/api';
import { hub } from '../../../src/lib/hub.svelte';
import { saySignIn } from '../../../src/lib/styleWords';
import { sectionOf, sectionShown } from '../../../src/lib/settings';
import type { Envelope, HubState } from '../../../src/lib/types';

const state = (more: Partial<HubState> = {}): HubState => ({ enabled: true, address: 'https://hub.example', account_page: 'https://hub.example/account', here: true, handle: '', profiles: {}, signin: null, ...more });
const no = (code: string) => new ApiError(409, { rushes_json: 1, command: 'x', ok: false, data: { code }, error: { kind: 'usage', message: 'no', fix: '' }, warnings: [] } as unknown as Envelope);

beforeEach(() => { app.caps.hub = true; hub.state = null; hub.about = null; hub.signing = false; hub.signProblem = ''; hub.untold = true; });
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.useRealTimers(); delete app.caps.hub; });

describe('the account', () => {
  it('is a part of the settings only where there is a site to sign in to', () => {
    expect(sectionShown('account', { hub: true })).toBe(true);
    expect(sectionOf('account', {})).toBe('general');
  });
  it('asks for a code, waits, and goes on by itself', async () => {
    vi.useFakeTimers();
    const get = vi.spyOn(app.client, 'hub').mockResolvedValue(state());
    vi.spyOn(app.client, 'hubAccount').mockResolvedValue({ handle: 'sam', may_write: true, since: '' });
    vi.spyOn(app.client, 'hubSignIn').mockResolvedValue({ state: 'waiting', code: 'BCDF-GHJK', link: 'https://hub.example/hub/device?code=BCDF-GHJK', message: '' });
    render(Account);
    await vi.advanceTimersByTimeAsync(0);
    await fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getByTestId('signin-code')).toHaveTextContent('BCDF-GHJK');
    get.mockResolvedValue(state({ signin: { state: 'confirm', code: '', link: '', handle: 'sam', message: '' } }));
    await vi.advanceTimersByTimeAsync(2100);
    expect(screen.getByRole('alert')).toHaveTextContent('Signed in as sam. Is this you?');
    const done = state({ handle: 'sam', signin: { state: 'done', code: '', link: '', message: '' } }); get.mockResolvedValue(done);
    const answer = vi.spyOn(app.client, 'hubSignInAnswer').mockResolvedValue(done);
    await fireEvent.click(screen.getByRole('button', { name: 'Yes, this is me' }));
    await vi.advanceTimersByTimeAsync(0);
    expect(answer).toHaveBeenCalledWith(true, 'sam');
    expect(screen.getByText('sam')).toBeInTheDocument();
    expect(screen.getByText('This sign-in is only for shared styles on hub.example. Rushes cannot see your e-mail address or change your account.')).toBeInTheDocument();
    expect(screen.queryByTestId('signin-code')).toBeNull();
  });
  it('says that the site ended the sign-in, and shows no name any more', async () => {
    vi.spyOn(app.client, 'hub').mockResolvedValueOnce(state({ handle: 'sam' })).mockResolvedValue(state());
    vi.spyOn(app.client, 'hubAccount').mockRejectedValue(no('signed_out'));
    render(Account);
    expect(await screen.findByRole('alert')).toHaveTextContent('You were signed out: hub.example no longer knows this sign-in.');
    expect(screen.queryByText('sam')).toBeNull();
  });
  it('leads only to an https page or to this computer', () => {
    for (const [page, link] of [['https://hub.example/account', true], ['http://127.0.0.1:9/hub/account', true], ['http://hub.example/x', false], ['javascript:alert(1)', false], ['http://127.0.0.1.evil.example/', false]] as const) {
      hub.state = state({ account_page: page });
      expect(hub.accountPage, page).toBe(link ? page : '');
    }
  });
  it('has nothing to say of the account on another device', async () => {
    vi.spyOn(app.client, 'hub').mockResolvedValue(state({ here: false, account_page: '' }));
    render(Account);
    expect(await screen.findByText(/only on the computer Rushes runs on/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
    expect(hub.accountMenu(() => undefined)).toEqual([]);
  });
  it('has a sentence for every way a sign-in ends, without the words of the protocol', () => {
    for (const why of ['expired_token', 'access_denied', 'no_handle', 'signed_out', 'closed', 'unreachable', 'bad_answer', 'not_saved', 'no_answer', 'changed', 'other', undefined])
      expect(saySignIn(why, 'the hub said no', 'hub.example'), String(why)).toMatch(/^[A-Z][^_]*\.$/);
  });
});
