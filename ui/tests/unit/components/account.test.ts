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
    expect(screen.getByRole('alert')).toHaveTextContent('sam. Is this you?');
    const done = state({ handle: 'sam', signin: { state: 'done', code: '', link: '', message: '' } }); get.mockResolvedValue(done);
    const answer = vi.spyOn(app.client, 'hubSignInAnswer').mockResolvedValue(done);
    await fireEvent.click(screen.getByRole('button', { name: 'Yes, this is me' }));
    await vi.advanceTimersByTimeAsync(0);
    expect(answer).toHaveBeenCalledWith(true, 'sam', undefined);
    expect(screen.getByText('sam')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Connected apps' })).toHaveAttribute('href', 'https://hub.example/account#apps');
    expect(screen.queryByTestId('signin-code')).toBeNull();
  });
  it('an older sign-in keeps sharing but offers no website list or one-hour promise', async () => {
    vi.spyOn(app.client, 'hub').mockResolvedValue(state({ handle: 'paper-boat', legacy: true, session_only: true }));
    vi.spyOn(app.client, 'hubAccount').mockResolvedValue({ handle: 'paper-boat', may_write: true, since: '' });
    render(Account);
    expect(await screen.findByText(/sign out and sign in again/)).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('This session only.');
    expect(screen.getByRole('status')).not.toHaveTextContent('one hour');
    expect(screen.queryByRole('link', { name: 'Saved tastes' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Refresh' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Sign out here' })).toBeEnabled();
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

describe('browser returns and website saves', () => {
  it('one click opens one browser and a stale start cannot revive a cancelled sign-in', async () => {
    let release!: () => void;
    const pending = new Promise<void>((resolve) => (release = resolve));
    hub.state = state({ signin: { state: 'failed', attempt: 'old', code: '', link: '', message: '' } });
    const signIn = vi.spyOn(app.client, 'hubSignIn').mockImplementation(async () => {
      await pending;
      return { state: 'waiting', method: 'browser', code: '', link: '', message: '' };
    });
    const answer = vi.spyOn(app.client, 'hubSignInAnswer').mockResolvedValue(state());
    const first = hub.signIn();
    await hub.signIn();
    await hub.cancelSignIn();
    expect(answer).toHaveBeenCalledWith(false, '', undefined);
    release();
    await first;
    expect(signIn).toHaveBeenCalledTimes(1);
    expect(hub.signing).toBe(false);
    expect(hub.state.signin).toBeNull();
  });

  it('a locked credential store needs a separate choice before the system can prompt', async () => {
    hub.state = state({ store_locked: true });
    const start = vi.spyOn(app.client, 'hubSignIn').mockRejectedValue(no('store_locked'));
    await hub.signIn();
    expect(start).not.toHaveBeenCalled();
    await hub.signIn('browser', false, true);
    expect(start).toHaveBeenCalledWith('browser', false, true);
    await hub.signIn('browser', true, true);
    expect(start).toHaveBeenLastCalledWith('browser', true, false);
    hub.locked = false;
  });

  it('permission changes update the website list only after approval and discard it on revocation', async () => {
    hub.state = state({ signed_in: true, label: '@paper-boat', permissions: ['hub'] });
    const check = vi.spyOn(app.client, 'hub').mockResolvedValue(state({ ...hub.state, permissions: ['hub', 'saved'] }));
    vi.spyOn(app.client, 'hubAccount').mockResolvedValue({ handle: 'paper-boat', may_write: true, since: '' });
    const read = vi.spyOn(app.client, 'hubLibrary').mockResolvedValue({ styles: [], published: [], offline: false, as_of: '2026-12-17T04:00:00Z' });
    await hub.look();
    expect(read).toHaveBeenCalledWith('saved', false);
    await vi.waitFor(() => expect(hub.library?.as_of).toBe('2026-12-17T04:00:00Z'));
    check.mockResolvedValue(state({ ...hub.state, permissions: ['hub'] }));
    await hub.look();
    expect(hub.library).toBeNull();
    expect(read).toHaveBeenCalledTimes(1);
  });

  it('does not fetch without permission or display a late private result to another account', async () => {
    let release!: () => void;
    const pending = new Promise<void>((resolve) => (release = resolve));
    hub.state = state({ signed_in: true, label: 'Account 123456', connection: 'first', permissions: ['hub'] });
    const read = vi.spyOn(app.client, 'hubLibrary').mockImplementation(async () => {
      await pending;
      return { styles: [], published: [], offline: false, as_of: '2026-12-17T04:00:00Z' };
    });
    await hub.readLibrary('saved');
    expect(read).not.toHaveBeenCalled();
    hub.state = { ...hub.state, permissions: ['hub', 'saved'] };
    const first = hub.readLibrary('saved');
    expect(read).toHaveBeenCalledWith('saved', false);
    vi.spyOn(app.client, 'hub').mockResolvedValue(state({ signed_in: true, label: 'Account 123456', connection: 'second', permissions: ['hub', 'saved'] }));
    await hub.load();
    release();
    await first;
    expect(hub.library).toBeNull();
    expect(hub.connection).toBe('second');
  });
});
