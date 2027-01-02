// App-wide state: the API client, capabilities, the route (hash based, so serve only needs to serve "/").
import { isSetupSection, type FirstSetup } from './firstSetup';
import { Client } from './api';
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
  modelJob?: string;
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
  if (parts[0] === 'setup') return { view: 'setup', take: null, profile: 'talking-head', ...(isSetupSection(parts[1]) ? { section: parts[1] } : {}), ...(parts[2] ? { modelJob: parts[2] } : {}) };
  if (parts[0] === 'hardware') return { view: 'hardware', take: null, profile: 'talking-head' };
  if (parts[0] === 'profiles' && parts[1] && parts[2] === 'share') return { view: 'styles', take: null, profile: 'talking-head', section: `share:${parts[1]}` };
  if (parts[0] === 'styles') return { view: 'styles', take: null, profile: 'talking-head', section: parts.slice(1).join('/') || undefined };
  if (parts[0] === 'profiles') return { view: 'profiles', take: null, profile: 'talking-head', section: parts[1] || undefined };
  // #/ai is the AI part of the settings (and all of them on a serve without the setup)
  if (parts[0] === 'ai') return { view: 'settings', take: null, profile: 'talking-head', section: 'ai' };
  if (parts[0] === 'settings' && parts[1] === 'models' && parts[2]) return { view: 'settings', take: null, profile: parts[3] || 'talking-head', section: 'models', modelJob: parts[2] };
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
  if (r.view === 'setup') return r.section ? `#/setup/${encodeURIComponent(r.section)}${r.modelJob ? '/' + encodeURIComponent(r.modelJob) : ''}` : '#/setup';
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
  // Keep the caller mounted underneath setup, including a draft or an unsubmitted recording.
  setupSection = $state<string | null>(null);
  setupPending = $state(false);
  updateChecksReady = $state(false);
  setupUpdates(state: FirstSetup) {
    // A dismissed draft can still be waiting for its first privacy choice.
    if (this.caps.updates && state.owner && (state.done || state.choices?.privacy || (state.first === false && !state.dismissed))) {
      this.updateChecksReady = true;
    }
  }
  repairJob = $state('');
  private routeChanged() {
    const next = parseHash(location.hash);
    if (next.view === 'setup' && this.caps.first_setup && next.section !== 'reports') {
      this.repairJob = next.modelJob ?? '';
      this.setupSection = next.section ?? '';
      if (this.route.view === 'setup') this.route = parseHash('#/');
      return;
    }
    this.setupSection = null;
    this.route = next;
  }
  closeSetup() {
    this.setupSection = null;
    history.replaceState(null, '', hashFor(this.route));
  }

  async init(): Promise<void> {
    if (typeof window !== 'undefined') {
      window.addEventListener('hashchange', () => this.routeChanged());
      // Keep the token out of the address bar once read (the cookie and the client carry it).
      if (this.client.token && history.replaceState) {
        const u = new URL(location.href);
        u.searchParams.delete('t');
        history.replaceState(null, '', u.toString());
      }
    }
    try {
      this.caps = await this.client.capabilities();
      rememberCaps(this.caps);
      this.updateChecksReady = !!this.caps.updates && !this.caps.first_setup;
      if (this.caps.first_setup) {
        this.routeChanged();
        if (this.setupSection === null) {
          const original = location.hash;
          void this.client.setup().then(state => {
            this.setupUpdates(state);
            this.setupPending = !state.done && !!state.dismissed;
            if (state.first && state.owner && this.route.view !== 'setup' && location.hash === original) this.go({ view: 'setup' });
          }).catch(() => undefined);
        }
      }
      this.client.resumable = this.caps.upload_resume === true; // an older serve takes whole files only
    } catch (e) {
      this.error(e, 'Could not reach Rushes');
    } finally {
      this.capsLoaded = true;
    }
  }

  go(r: Partial<Route>): void {
    location.hash = hashFor(r.view === 'setup' ? r : { ...this.route, ...r });
  }

  /** A short confirmation, or what went wrong. One follow-up action, such as Undo after a delete, makes it stay longer. */
  toast(tone: Tone, text: string, fix?: string, action?: NoticeAction): void {
    notices.post({ tone, text, fix: fix ? sentence(fix) : undefined, main: action });
  }
  error(e: unknown, what: string): void {
    const { text, fix } = plainError(e);
    this.toast('error', `${what}: ${text}`, fix);
  }
}

export const app = new AppState();
