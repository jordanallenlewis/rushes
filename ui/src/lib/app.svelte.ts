// App-wide state: the API client, capabilities, the route (hash based, so serve only needs to serve "/").
import { ApiError, Client } from './api';
import { capsSeen, drawn, rememberCaps, type LayoutCap } from './capsSeen';
import { sentence } from './conversation';
import type { NoticeAction, Tone } from './noticeModel';
import { notices } from './notices.svelte';
import { plainError } from './plainError';
import type { Capabilities } from './types';

export type View = 'takes' | 'new' | 'setup' | 'settings' | 'hardware' | 'profiles' | 'styles' | 'edit' | 'export' | 'storyboard' | 'run' | 'review' | 'outputs';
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
    const view = parts[3] === 'export' || parts[3] === 'outputs' ? 'export' : 'edit';
    const section = parts[3] === 'storyboard' ? 'parts' : parts[4];
    return { view, take: parts[1], profile: parts[2] || 'talking-head', ...(section ? { section } : {}) };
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
  const page = r.view === 'outputs' || r.view === 'export' ? 'export'
    : r.view === 'storyboard' || (r.view === 'edit' && r.section === 'parts') ? 'edit/parts' : 'edit';
  return `#/take/${encodeURIComponent(r.take)}/${encodeURIComponent(r.profile ?? 'talking-head')}/${page}`;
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

  async init(): Promise<void> {
    if (typeof window !== 'undefined') {
      const navigate = () => {
        this.route = parseHash(location.hash);
        if (this.route.view === 'edit' || this.route.view === 'export') {
          const hash = hashFor(this.route);
          if (hash !== location.hash) history.replaceState(history.state, '', hash);
        }
      };
      window.addEventListener('hashchange', navigate);
      navigate();
      // Keep the token out of the address bar once read (the cookie and the client carry it).
      if (this.client.token && history.replaceState) {
        const u = new URL(location.href);
        u.searchParams.delete('t');
        history.replaceState(null, '', u.toString());
      }
    }
    this.client.onUnavailable = () => this.disconnected();
    await this.check();
  }

  // One reconnect loop for the whole studio, even when several requests fail together.
  offline = $state(false);
  prolonged = $state(false);
  connectedAgain = $state(false);
  generation = $state(0);
  private retry?: ReturnType<typeof setTimeout>;
  private late?: ReturnType<typeof setTimeout>;
  private checked = 0;

  disconnected(): void {
    if (this.offline) return;
    this.offline = true;
    this.connectedAgain = false;
    this.late = setTimeout(() => (this.prolonged = true), 15000);
    this.retry = setTimeout(() => void this.check(), 2000);
  }
  async check(): Promise<void> {
    clearTimeout(this.retry);
    const seq = ++this.checked;
    try {
      const caps = await this.client.capabilities(AbortSignal.timeout(this.offline ? 4000 : 15000));
      if (this.checked !== seq) return;
      this.caps = caps;
      rememberCaps(caps);
      this.client.resumable = caps.upload_resume === true;
      this.capsLoaded = true;
      if (this.offline) {
        clearTimeout(this.retry);
        clearTimeout(this.late);
        this.offline = this.prolonged = false;
        this.connectedAgain = true;
        setTimeout(() => (this.connectedAgain = false), 4000);
        this.generation++; // re-read every resource of the open page, including the event stream
      }
    } catch (e) {
      if (this.checked !== seq) return;
      if (!this.offline && e instanceof ApiError && e.status > 0 && e.status < 500) {
        this.capsLoaded = true;
        this.error(e, 'Could not open Rushes');
        return;
      }
      if (!this.offline) this.disconnected();
      else this.retry = setTimeout(() => void this.check(), 2000);
    }
  }

  go(r: Partial<Route>): void {
    location.hash = hashFor({ ...this.route, ...(r.view ? { section: undefined } : {}), ...r });
  }

  /** A short confirmation, or what went wrong. One follow-up action, such as Undo after a delete, makes it stay longer. */
  toast(tone: Tone, text: string, fix?: string, action?: NoticeAction): void {
    if (this.offline) return;
    notices.post({ tone, text, fix: fix ? sentence(fix) : undefined, main: action });
  }
  error(e: unknown, what: string): void {
    if (this.offline || (e instanceof ApiError && e.status === 0)) return;
    const { text, fix } = plainError(e);
    this.toast('error', `${what}: ${text}`, fix);
  }
}

export const app = new AppState();
