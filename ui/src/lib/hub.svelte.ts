// Shared styles in the studio: who is signed in, what the list last showed (so that going back finds it as it was),
// the project somebody came from, and drafts that are being tried. The server talks to the site, never this page.
import { app } from './app.svelte';
import { notices } from './notices.svelte';
import { trouble, type Trouble } from './styleWords';
import type { HubState, Run, StyleCard, StyleHave, StyleSort } from './types';

export interface Tried { style: string; take: string; profile: string; run: Run; had: boolean }

class Hub {
  state = $state.raw<HubState | null>(null);
  q = $state(''); kind = $state(''); pace = $state(''); sort = $state<StyleSort>('best');
  styles = $state.raw<StyleCard[] | null>(null);
  page = $state(1); more = $state(false); copyOf = $state<string | null>(null); copyBecause = $state('');
  loading = $state(false); trouble = $state.raw<Trouble | null>(null);
  scroll = 0;
  /** The project that is waiting for a style, and the one picked for it. */
  forTake = $state<string | null>(null);
  picked = $state<string | null>(null);
  /** The profile that project had chosen when somebody went looking: what to compare with, and what it keeps. */
  forProfile = $state('');
  /** A profile whose update is to be shown at once. */
  showUpdate = '';
  tried = $state.raw<Tried | null>(null);
  /** What the last check for updates said. Only asked when the person opens shared styles or presses the button. */
  have = $state.raw<StyleHave[]>([]);
  checking = $state(false); checked = $state(false);
  /** The date of the signed list when no newer one came for days. */
  listOld = $state<string | null>(null);
  /** Signed out here, but the site could not be told. */
  untold = $state(false);
  signing = $state(false); signProblem = $state('');
  /** The card or page whose clip is playing: one at a time. */
  playing = $state('');
  private asked = 0;
  private abort: AbortController | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;

  get handle(): string { return this.state?.handle ?? ''; }
  get filtered(): boolean { return !!(this.q.trim() || this.kind || this.pace); }

  async load(): Promise<void> {
    if (!app.caps.hub) return;
    try { this.state = await app.client.hub(); } catch { /* the list says what is wrong */ }
  }
  /** The list from its first page, or the next one. */
  async search(next = false): Promise<void> {
    const n = ++this.asked; const page = next ? this.page + 1 : 1;
    this.abort?.abort(); this.abort = new AbortController();
    this.loading = true;
    if (!next) this.scroll = 0;
    try {
      const d = await app.client.sharedStyles({ q: this.q.trim() || undefined, kind: this.kind || undefined, pace: this.pace || undefined, sort: this.sort, page }, this.abort.signal);
      if (n !== this.asked) return;
      const known = new Set(next ? this.styles?.map((s) => s.id) : []);
      this.styles = next ? [...(this.styles ?? []), ...d.styles.filter((s) => !known.has(s.id))] : d.styles;
      this.page = page; this.more = d.more && page < 50; this.copyOf = d.copy_of; this.copyBecause = d.copy_because ?? ''; this.listOld = d.list_old ?? null; this.trouble = null;
    } catch (e) {
      if (n !== this.asked) return;
      if (next) app.toast('error', trouble(e).title, trouble(e).text); else { this.trouble = trouble(e); this.styles = null; }
    } finally { if (n === this.asked) this.loading = false; }
  }
  /** Newer versions of the styles somebody has. Rushes never asks the site by itself (SECURITY.md). */
  async check(): Promise<void> {
    if (this.checking) return;
    this.checking = true;
    try { this.have = (await app.client.styleUpdates()).profiles; this.checked = true; this.tellNews(); } finally { this.checking = false; }
  }
  /** In the bell's list, not on screen: the person is looking at the styles already. */
  private tellNews(): void {
    for (const h of this.have) {
      if (this.news(h.profile) !== 'Update') continue;
      notices.post({ key: `style:${h.profile}`, topic: 'styles', quiet: true, text: `The style of ${h.profile} has a newer version.`, main: { label: 'See the update', run: () => { this.showUpdate = h.profile; app.go({ view: 'styles', section: h.style }); } } });
    }
  }
  /** The word beside a profile: what the last check found, against the version it has now. */
  news(profile: string): '' | 'Update' | 'Taken down' {
    const h = this.have.find((x) => x.profile === profile); const now = this.state?.profiles[profile];
    if (!h || !now) return '';
    return h.blocked ? 'Taken down' : (h.newest ?? 0) > Number(now.split('@')[1]) ? 'Update' : '';
  }
  clear(): void { this.q = ''; this.kind = ''; this.pace = ''; void this.search(); }
  async turn(on: boolean): Promise<void> {
    try { this.state = await app.client.hubSwitch(on); this.styles = null; this.trouble = null; await this.search(); } catch (e) { app.error(e, 'Could not switch shared styles'); }
  }

  async signIn(): Promise<void> {
    if (this.signing) return;
    this.signing = true; this.signProblem = ''; this.untold = false;
    try {
      const signin = await app.client.hubSignIn();
      if (this.state) this.state = { ...this.state, signin };
      else await this.load();
      this.wait();
    } catch (e) { this.signing = false; const t = trouble(e); this.signProblem = `${t.title}. ${t.text}`; }
  }
  private wait(): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(async () => {
      await this.load();
      const s = this.state?.signin;
      if (s?.state === 'waiting') return this.wait();
      this.signing = false;
      if (this.handle) { app.toast('ok', `Signed in as ${this.handle}`); return; }
      this.signProblem = s?.message ? `It did not work: ${s.message}.` : 'It did not work. Get a new code.';
    }, 2000);
  }
  /** Leave the code alone: nothing is signed in, and the server stops waiting. */
  async cancelSignIn(): Promise<void> {
    clearTimeout(this.timer); this.signing = false; this.signProblem = '';
    try { await app.client.hubSignOut(); } catch { /* nothing was signed in */ }
    await this.load();
  }
  async signOut(): Promise<void> {
    try { const d = await app.client.hubSignOut(); await this.load(); this.untold = d.signed_out && d.told === false; if (!this.untold) app.toast('ok', 'Signed out'); } catch (e) { app.error(e, 'Could not sign out'); }
  }
}
export const hub = new Hub();
