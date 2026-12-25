// App-wide state: the API client, capabilities, the route (hash based, so serve only needs to serve "/").
import { Client, capabilitiesOf } from './api';
import { Mesh } from './mesh.svelte';
import { capsSeen, drawn, rememberCaps, type LayoutCap } from './capsSeen';
import { sentence } from './conversation';
import type { NoticeAction, Tone } from './noticeModel';
import { notices } from './notices.svelte';
import { plainError } from './plainError';
import type { Capabilities, MeshDevice } from './types';

export type View = 'takes' | 'new' | 'setup' | 'settings' | 'hardware' | 'profiles' | 'styles' | 'storyboard' | 'run' | 'review' | 'outputs';
export interface Route {
  view: View;
  take: string | null;
  profile: string;
  /** new: `footage` adds files to a project whose storyboard asked for a shot, and goes back to it. The part of the settings that is open (#/settings/appearance), or the profile that is (#/profiles/vlog). */
  /** styles: nothing for the list, `handle/name` for one style, `@handle` for a person's, `share:profile` for sharing one of yours. */
  section?: string;
  /** The paired device that holds this project (#/on/<device>/take/...); none for a project of this one. */
  device?: string;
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
    return { view: 'takes', take: null, profile: 'talking-head' };
  }
  if (parts[0] === 'on' && /^[0-9a-f]{16}$/.test(parts[1] ?? '') && (parts[2] === 'take' || parts[2] === 'new') && parts[3]) {
    return { ...parseHash(`#/${parts.slice(2).map(encodeURIComponent).join('/')}`), device: parts[1] };
  }
  if (parts[0] === 'new') return { view: 'new', take: parts[1] || null, profile: parts[3] || 'talking-head', ...(parts[2] === 'footage' ? { section: 'footage' } : {}) };
  // #/setup/reports is the one step about usage reports, for an update of a Rushes that was set up before
  if (parts[0] === 'setup') return { view: 'setup', take: null, profile: 'talking-head', ...(parts[1] === 'reports' ? { section: 'reports' } : {}) };
  if (parts[0] === 'hardware') return { view: 'hardware', take: null, profile: 'talking-head' };
  if (parts[0] === 'profiles' && parts[1] && parts[2] === 'share') return { view: 'styles', take: null, profile: 'talking-head', section: `share:${parts[1]}` };
  if (parts[0] === 'styles') return { view: 'styles', take: null, profile: 'talking-head', section: parts.slice(1, 3).join('/') || undefined };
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

/** What is on a project's own pages, and so on the device that holds it. */
const OF_A_PROJECT: View[] = ['new', 'storyboard', 'run', 'review', 'outputs'];

export function hashFor(r: Partial<Route>): string {
  if (r.device && r.take && OF_A_PROJECT.includes(r.view ?? 'run')) return `#/on/${r.device}/${hashFor({ ...r, device: undefined }).slice(2)}`;
  if (r.view === 'new') return !r.take ? '#/new' : `#/new/${encodeURIComponent(r.take)}${r.section === 'footage' ? `/footage/${encodeURIComponent(r.profile ?? 'talking-head')}` : ''}`;
  if (r.view === 'settings' || r.view === 'profiles') return r.section ? `#/${r.view}/${encodeURIComponent(r.section)}` : `#/${r.view}`;
  if (r.view === 'styles') return r.section?.startsWith('share:') ? `#/profiles/${encodeURIComponent(r.section.slice(6))}/share` : styleHref(r.section);
  if (r.view === 'setup') return r.section === 'reports' ? '#/setup/reports' : '#/setup';
  if (r.view === 'hardware') return '#/hardware';
  if (!r.take || r.view === 'takes') return '#/';
  return `#/take/${encodeURIComponent(r.take)}/${encodeURIComponent(r.profile ?? 'talking-head')}/${r.view ?? 'run'}`;
}

const BASE = typeof location === 'undefined' ? 'http://127.0.0.1/' : location.href;
const NOTHING: Capabilities = { feedback: false, draft: false, open_folder: false, signoff: false, new_take: false, upload: false, example: false, source_media: false };

class AppState {
  /** This device's own studio and what it can do: settings, hardware, styles, the lists of the shell. */
  readonly here = new Client({ base: BASE });
  hereCaps = $state<Capabilities>({ ...NOTHING });
  /** The other devices of the device mesh and their projects. */
  readonly mesh = new Mesh();
  private readonly there = new Map<string, Client>();
  /** This server has no sign-off: nothing asks for one and no button offers it. Unknown until the server has answered. */
  get noSignoff(): boolean { return this.capsLoaded && !this.caps.signoff; }
  capsLoaded = $state(false);
  private seen = capsSeen();
  /** Draw what depends on a capability of this device? Before the server answers, as it answered last time: nothing jumps in
   *  later. The shell and the settings ask it, also while a project of another device is open. */
  has(key: LayoutCap): boolean { return drawn(key, this.hereCaps, this.capsLoaded, this.seen); }
  route = $state<Route>(parseHash(typeof location === 'undefined' ? '' : location.hash));
  sheet = $state(false);
  /** The device that holds the open project; null for this one. */
  readonly on = $derived<MeshDevice | null>(this.mesh.find(this.route.device));
  private readonly thereCaps = $derived(this.capsOf(this.route.device));

  /** The studio of the device that holds the open project, and what can be done there. The same pages work with both. */
  get client(): Client { return this.clientOf(this.route.device); }
  get caps(): Capabilities { return this.route.device ? this.thereCaps : this.hereCaps; }
  set caps(c: Capabilities) { this.hereCaps = c; }
  clientOf(device = ''): Client {
    if (!device) return this.here;
    let c = this.there.get(device);
    if (!c) {
      c = new Client({ base: BASE, token: this.here.token, device });
      this.there.set(device, c);
    }
    c.resumable = this.mesh.find(device)?.capabilities.upload_resume !== false;
    return c;
  }
  capsOf(device = ''): Capabilities {
    if (!device) return this.hereCaps;
    const d = this.mesh.find(device);
    return d ? capabilitiesOf(d.capabilities) : NOTHING;
  }

  async init(): Promise<void> {
    if (typeof window !== 'undefined') {
      window.addEventListener('hashchange', () => (this.route = parseHash(location.hash)));
      // Keep the token out of the address bar once read (the cookie and the client carry it).
      if (this.here.token && history.replaceState) {
        const u = new URL(location.href);
        u.searchParams.delete('t');
        history.replaceState(null, '', u.toString());
      }
    }
    try {
      const caps = await this.here.capabilities();
      rememberCaps(caps);
      this.here.resumable = caps.upload_resume === true; // an older serve takes whole files only
      if (this.route.device && caps.mesh_projects) await this.mesh.refresh(this.here); // the page opens on that device
      this.hereCaps = caps;
    } catch (e) {
      this.error(e, 'Could not reach Rushes');
    } finally {
      this.capsLoaded = true;
    }
  }

  go(r: Partial<Route>): void {
    location.hash = hashFor({ ...this.route, ...r });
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
