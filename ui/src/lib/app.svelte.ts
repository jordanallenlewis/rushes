// App-wide state: the API client, capabilities, the route (hash based, so serve only needs to serve "/").
import { ApiError, Client } from './api';
import { capsSeen, drawn, rememberCaps, type LayoutCap } from './capsSeen';
import { sentence } from './conversation';
import type { NoticeAction, Tone } from './noticeModel';
import { notices } from './notices.svelte';
import { plainError } from './plainError';
import type { Capabilities } from './types';

export type View = 'takes' | 'new' | 'setup' | 'settings' | 'hardware' | 'profiles' | 'styles' | 'storyboard' | 'run' | 'review' | 'outputs';
export interface Route {
  view: View;
  take: string | null;
  profile: string;
  /** new: `footage` adds files to a project whose storyboard asked for a shot, and goes back to it. The part of the settings that is open (#/settings/appearance), or the profile that is (#/profiles/vlog). */
  /** styles: nothing for the list, `saved` for the ones somebody keeps, `handle/name` for one style, `@handle` for a person's, `share:profile` for sharing one of yours. */
  section?: string;
}

/** The address of the list, of one style (`handle/name`) or of a person (`@handle`). */
export function styleHref(section?: string): string {
  return section ? `#/styles/${section.split('/').map(encodeURIComponent).join('/')}` : '#/styles';
}

export function parseHash(hash: string): Route {
  let parts: string[];
  try {
    parts = hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  } catch {
    // half a letter at the end of a link that was cut off: the page of the styles says so
    if (/^#\/?styles\//.test(hash)) return { view: 'styles', take: null, profile: 'talking-head', section: hash.replace(/^#\/?styles\//, '') };
    return { view: 'takes', take: null, profile: 'talking-head' };
  }
  if (parts[0] === 'new') return { view: 'new', take: parts[1] || null, profile: parts[3] || 'talking-head', ...(parts[2] === 'footage' ? { section: 'footage' } : {}) };
  // #/setup/reports is the one step about usage reports, for an update of a Rushes that was set up before
  if (parts[0] === 'setup') return { view: 'setup', take: null, profile: 'talking-head', ...(parts[1] === 'reports' ? { section: 'reports' } : {}) };
  if (parts[0] === 'hardware') return { view: 'hardware', take: null, profile: 'talking-head' };
  if (parts[0] === 'profiles' && parts[1] && parts[2] === 'share') return { view: 'styles', take: null, profile: 'talking-head', section: `share:${parts[1]}` };
  if (parts[0] === 'styles') return { view: 'styles', take: null, profile: 'talking-head', section: parts.slice(1).join('/') || undefined };
  if (parts[0] === 'profiles') return { view: 'profiles', take: null, profile: 'talking-head', section: parts[1] || undefined };
  // #/ai is the AI part of the settings (and all of them on a serve without the setup)
  if (parts[0] === 'ai') return { view: 'settings', take: null, profile: 'talking-head', section: 'ai' };
  if (parts[0] === 'settings') return { view: 'settings', take: null, profile: 'talking-head', section: parts[1] || undefined };
  if (parts[0] === 'take' && parts[1]) {
    const view = (['storyboard', 'review', 'outputs'] as const).find((v) => v === parts[3]) ?? 'run';
    return { view, take: parts[1], profile: parts[2] || 'talking-head' };
  }
  return { view: 'takes', take: null, profile: 'talking-head' };
}

export function hashFor(r: Partial<Route>): string {
  if (r.view === 'new') return !r.take ? '#/new' : `#/new/${encodeURIComponent(r.take)}${r.section === 'footage' ? `/footage/${encodeURIComponent(r.profile ?? 'talking-head')}` : ''}`;
  if (r.view === 'settings' || r.view === 'profiles') return r.section ? `#/${r.view}/${encodeURIComponent(r.section)}` : `#/${r.view}`;
  if (r.view === 'styles') return r.section?.startsWith('share:') ? `#/profiles/${encodeURIComponent(r.section.slice(6))}/share` : styleHref(r.section);
  if (r.view === 'setup') return r.section === 'reports' ? '#/setup/reports' : '#/setup';
  if (r.view === 'hardware') return '#/hardware';
  if (!r.take || r.view === 'takes') return '#/';
  return `#/take/${encodeURIComponent(r.take)}/${encodeURIComponent(r.profile ?? 'talking-head')}/${r.view ?? 'run'}`;
}

class AppState {
  client = new Client({ base: typeof location === 'undefined' ? 'http://127.0.0.1/' : location.href });
  caps = $state<Capabilities>({ feedback: false, draft: false, open_folder: false, signoff: false, new_take: false, upload: false, example: false, source_media: false });
  /** This server has no sign-off: nothing asks for one and no button offers it. Unknown until the server has answered. */
  get noSignoff(): boolean { return this.capsLoaded && !this.caps.signoff; }
  capsLoaded = $state(false);
  private seen = capsSeen();
  /** Draw what depends on a capability? Before the server answers, as it answered last time: nothing jumps in later. */
  has(key: LayoutCap): boolean { return drawn(key, this.caps, this.capsLoaded, this.seen); }
  route = $state<Route>(parseHash(typeof location === 'undefined' ? '' : location.hash));
  sheet = $state(false);

  /** Why the server is lost: it does not answer (`away`), it refuses this page's address (`link`, after a start with
   * a new token), or it cannot even say what it can do (`error`). It is asked again until it does. */
  lost = $state<false | 'away' | 'link' | 'error'>(false);
  /** Seconds since the first sign that the server is gone; null while it is there. */
  lostFor = $state<number | null>(null);
  /** It answered again a moment ago. */
  justBack = $state(false);
  private since = 0;
  private tick: ReturnType<typeof setInterval> | undefined;
  /** Nothing that needs the server can be done now. */
  get away(): boolean { return !!this.lost; }
  /** A sign that the server may be gone: it is asked before a page says so. */
  doubt(): void { this.reached(false); }
  private missing(): void {
    this.since ||= Date.now();
    const count = () => { this.lostFor = (Date.now() - this.since) / 1000; };
    count();
    this.tick ??= setInterval(count, 500);
  }
  private there(): void {
    clearInterval(this.tick);
    this.tick = undefined;
    this.since = 0;
    this.lostFor = null;
  }

  /** The server has said what it can do: without that a page would claim that things are missing here. */
  known = $state(false);
  /** Counts how often the server came back: a page reads again what it could not read (whenBack.svelte.ts). */
  back = $state(0);
  private asking: Promise<void> | null = null;
  private again: ReturnType<typeof setTimeout> | null = null;

  private stopAsking: AbortController | null = null;

  /** Ask what the server can do; while it does not say, ask again every few seconds. One question at a time; `now`
   * (a person pressed) drops the one that is under way and asks a new one. */
  connect(now = false): Promise<void> {
    if (this.asking && !now) return this.asking;
    this.stopAsking?.abort();
    const mine = (this.stopAsking = new AbortController());
    const asked = this.ask(mine).finally(() => { if (this.asking === asked) this.asking = null; });
    return (this.asking = asked);
  }
  private async ask(mine: AbortController): Promise<void> {
    // a computer that fell asleep takes the question and never answers. The first start may take long, a return may not.
    const limit = setTimeout(() => mine.abort(), this.known || this.lost ? 6000 : 20_000);
    if (this.again) clearTimeout(this.again);
    this.again = null;
    try {
      const caps = await this.client.capabilities(mine.signal);
      if (this.stopAsking !== mine) return;
      // the same answer after a short break is no news: a page would load again what somebody has not saved yet
      if (!this.known || JSON.stringify(caps) !== JSON.stringify($state.snapshot(this.caps))) this.caps = caps;
      rememberCaps(caps);
      this.client.resumable = this.caps.upload_resume === true; // an older serve takes whole files only
      const was = this.known && this.lost;
      this.known = true;
      this.lost = false;
      this.there();
      if (was) {
        this.back++;
        this.justBack = true;
        setTimeout(() => (this.justBack = false), 4000);
        notices.withdraw('connection');
      }
    } catch (e) {
      if (this.stopAsking !== mine) return; // a newer question took its place
      const status = e instanceof ApiError ? e.status : -1;
      this.lost = status === 0 ? 'away' : status === 401 || status === 403 ? 'link' : 'error';
      this.missing();
      this.again = setTimeout(() => void this.connect(), 3000);
    } finally { clearTimeout(limit); }
  }
  /** A request got no answer: one can be lost on its way, so the server is asked once more before the page says so. */
  private reached(answered: boolean): void {
    if (!answered) this.since ||= Date.now();
    else if (!this.lost && !this.again && !this.asking) this.since = 0;
    if (answered || this.asking || this.again || !this.known) return;
    this.again = setTimeout(() => void this.connect(), 800);
  }

  async init(): Promise<void> {
    if (typeof window !== 'undefined') {
      window.addEventListener('hashchange', () => (this.route = parseHash(location.hash)));
      // Keep the token out of the address bar once read (the cookie and the client carry it).
      if (this.client.token && history.replaceState) {
        const u = new URL(location.href);
        u.searchParams.delete('t');
        history.replaceState(null, '', u.toString());
      }
    }
    this.client.onreach = (answered) => this.reached(answered);
    await this.connect();
    this.capsLoaded = true;
  }

  go(r: Partial<Route>): void {
    location.hash = hashFor({ ...this.route, ...r });
  }

  /** A short confirmation, or what went wrong. One follow-up action, such as Undo after a delete, makes it stay longer. */
  toast(tone: Tone, text: string, fix?: string, action?: NoticeAction): void {
    notices.post({ tone, text, fix: fix ? sentence(fix) : undefined, main: action });
  }
  /** Something could not be asked. While the server is gone the page says so already; for a single lost request there is
   * one notice, whatever was asked, and it goes when the server answers. */
  private unreached(what: string): void {
    this.reached(false);
    if (!this.known || this.lost) return;
    setTimeout(() => {
      if (this.lost) return;
      notices.post({ key: 'connection', tone: 'error', text: `${what}: Rushes did not answer.`, fix: 'Nothing is lost. Try again.' });
    }, 1500);
  }
  error(e: unknown, what: string): void {
    // the page itself says that nothing answers, once and in one place
    if (e instanceof ApiError && e.status === 0) return this.unreached(what);
    const { text, fix } = plainError(e);
    this.toast('error', `${what}: ${text}`, fix);
  }
}

export const app = new AppState();
