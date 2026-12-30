// Shared styles in the studio: who is signed in, what the list last showed (so that going back finds it as it was),
// the project somebody came from, and drafts that are being tried. The server talks to the site, never this page.
import { tick } from 'svelte';
import { ApiError } from './api';
import { app } from './app.svelte';
import { notices } from './notices.svelte';
import { comeForward, watchSignIn } from './platform';
import { codeOf, saySignIn, trouble, type Trouble } from './styleWords';
import type { HubAccount, HubLibrary, HubState, StyleCard, StyleHave, StyleLook, StyleScreen, StyleShelf, StyleSort } from './types';

const OPEN = 'rushes.styles.open';

/** What was asked for is there now, in place of the sign-in: the keyboard goes on in it. */
async function goOn(box: Element | null | undefined): Promise<void> {
  await tick();
  if (document.activeElement === document.body) box?.querySelector<HTMLElement>('input, textarea, select, a.btn, button')?.focus();
}

class Hub {
  state = $state.raw<HubState | null>(null);
  q = $state(''); kind = $state(''); pace = $state(''); screen = $state<StyleScreen | ''>(''); sort = $state<StyleSort>('best');
  styles = $state.raw<StyleCard[] | null>(null);
  /** The first page by kind of video, before somebody looks for anything. No shelf is empty, and a style stands on one. */
  shelves = $state.raw<StyleShelf[]>([]);
  page = $state(1); more = $state(false); copyOf = $state<string | null>(null); copyBecause = $state('');
  loading = $state(false); trouble = $state.raw<Trouble | null>(null);
  scroll = 0;
  /** The project that is waiting for a style, and the one picked for it. */
  forTake = $state<string | null>(null);
  picked = $state<string | null>(null);
  /** The profile that project had chosen when somebody went looking: what to compare with, and what it keeps. */
  forProfile = $state('');
  /** A profile whose update is to be shown at once. */
  showUpdate = $state('');
  /** The project that was open last in this window: what a style is tried on, and used for, unless somebody says another. */
  openTake = $state(session(OPEN));
  /** The quick look there is: one at a time, on this computer. */
  trial = $state.raw<StyleLook | null>(null);
  private following: ReturnType<typeof setTimeout> | undefined;
  /** Goes up with every look begun or ended here: an answer that was asked for before that knows nothing of it. */
  private turnOfLook = 0;
  private saving: Promise<void> = Promise.resolve();
  /** The styles somebody keeps for later. Private: a list on this computer. Null before it was read. */
  saved = $state.raw<StyleCard[] | null>(null);
  /** What the last check for updates said. Only asked when the person opens shared styles or presses the button. */
  have = $state.raw<StyleHave[]>([]);
  checking = $state(false); checked = $state(false);
  /** The date of the signed list when no newer one came for days. */
  listOld = $state<string | null>(null);
  /** The person has read that the site has not heard of the sign-out yet. */
  private read = $state(false);
  /** What the site last said of the sign-in: null before it was asked, `offline` when it did not answer. */
  about = $state.raw<HubAccount | 'offline' | null>(null);
  signing = $state(false); signProblem = $state(''); locked = $state(false);
  starting = $state(false);
  private changing = 0;
  private reading = 0;
  private privateList = 0;
  library = $state.raw<HubLibrary | null>(null);
  libraryKind = $state<'saved' | 'published'>('saved');
  fetching = $state(false); libraryError = $state('');
  private clearPrivate() {
    ++this.privateList;
    this.library = null; this.libraryError = ''; this.fetching = false;
  }
  get signedIn(): boolean { return !this.elsewhere && !!(this.state?.signed_in ?? this.handle); }
  get label(): string { return this.signedIn ? this.state?.label || this.handle : ''; }
  get connection(): string { return this.signedIn ? this.state?.connection || this.label : ''; }
  get webSaves(): boolean { return this.signedIn && !this.state?.legacy && !!this.state?.permissions?.includes('saved'); }
  get appsPage(): string { return this.accountPage && `${this.accountPage}#apps`; }
  get savedPage(): string { return this.accountPage && new URL('/styles/saved', this.accountPage).href; }

  private receive(state: HubState) {
    const name = this.label, site = this.state?.address, previous = this.connection;
    const rights = this.state?.permissions?.join();
    this.state = state;
    if (this.connection !== previous || this.label !== name || site !== state.address || !this.signedIn) {
      this.about = null;
      notices.forget('account-signin');
      this.clearPrivate();
    } else if (rights !== state.permissions?.join()) this.clearPrivate();
  }
  async readLibrary(list: 'saved' | 'published'): Promise<void> {
    if (!this.signedIn || (list === 'saved' ? !this.webSaves : !this.handle)) return;
    if (this.libraryKind !== list) this.clearPrivate();
    else if (this.fetching) return;
    const n = ++this.privateList;
    this.libraryKind = list; this.fetching = true; this.libraryError = '';
    try {
      const result = await app.client.hubLibrary(list, !this.state?.enabled);
      if (n === this.privateList) this.library = result;
    } catch (e) {
      if (n !== this.privateList) return;
      if ((e instanceof ApiError && [401, 403].includes(e.status)) || ['signed_out', 'insufficient_scope', 'changed'].includes(codeOf(e))) {
        this.clearPrivate();
        await this.load();
      } else this.libraryError = trouble(e).text;
    } finally { if (n === this.privateList) this.fetching = false; }
  }
  async changeLibrary(choice: { clear: true } | { picture: boolean }) {
    try {
      if ('clear' in choice) this.clearPrivate();
      await app.client.changeLibrary(choice);
      await this.load();
      if ('clear' in choice) app.toast('ok', 'Downloaded list cleared');
    } catch (e) { app.error(e, 'Could not change the library'); }
  }
  /** What came of a no: not a problem. */
  signNote = $state('');
  /** The card or page whose clip is playing: one at a time. */
  playing = $state('');
  private asked = 0;
  private abort: AbortController | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;

  get handle(): string { return this.state?.handle ?? ''; }
  /** The site by its name, such as rushes.cloud. */
  get site(): string { try { return new URL(this.state?.address ?? '').hostname; } catch { return 'the site'; } }
  /** The person's page there: only an https address, or this computer's own. */
  get accountPage(): string { const p = this.state?.account_page ?? ''; return /^(https:\/\/|http:\/\/(127\.0\.0\.1|localhost)[:/])/.test(p) ? p : ''; }
  /** The studio is open on another device than the one it runs on: the account is not for that one. */
  get elsewhere(): boolean { return this.state?.here === false; }
  /** The part of that page about shared styles: the handle, and why somebody may not write. */
  get reasonPage(): string { return this.accountPage && `${this.accountPage}#shared`; }
  /** Why there is no signing in here, "" when there is. */
  get elsewhereWhy(): string {
    if (!this.elsewhere) return '';
    return this.state?.account === false
      ? 'This Rushes runs as a server, and the account is switched off on it. To sign in, use Rushes on your own computer. Finding and getting tastes works here too.'
      : 'You opened Rushes from another device or through another server. Signing in works only on the computer Rushes runs on: in the app there, or in a browser there at Rushes’ own address. Finding and getting tastes works here too.';
  }
  /** Signed out here, and the site could not be told so far. */
  get untold(): boolean { return !!this.state?.ending && !this.signedIn && !this.read; }
  set untold(on: boolean) { this.read = !on; }
  /** Nothing is searched, narrowed or sorted: the list as somebody finds it. */
  get asFound(): boolean { return !this.filtered && this.sort === 'best'; }
  get filtered(): boolean { return !!(this.q.trim() || this.kind || this.pace || this.screen); }

  async load(): Promise<void> {
    if (!app.caps.hub) return;
    const turn = this.turnOfLook;
    const n = ++this.reading;
    try {
      const state = await app.client.hub();
      if (n !== this.reading) return;
      this.receive(state);
    } catch { /* the list says what is wrong */ return; }
    if (this.state && turn === this.turnOfLook && this.state.look?.id !== this.trial?.id) { this.trial = this.state.look ?? null; this.follow(); } // after a reload, or from another tab
    if (this.open && !this.signing) { this.signing = true; this.wait(); } // started before a reload, or in another tab
  }
  /** A sign-in is under way: the code is out, or the person is asked whether the account is theirs. */
  private get open(): boolean { return this.state?.signin?.state === 'waiting' || this.state?.signin?.state === 'confirm'; }
  /** Ask the site whether the sign-in still counts. Only when the person opens their account. */
  async look(): Promise<void> {
    if (!this.signedIn || !this.state?.enabled) return;
    const previous = this.connection, n = this.changing, approved = this.webSaves;
    try {
      const about = await app.client.hubAccount();
      if (previous !== this.connection || n !== this.changing) return;
      this.about = about;
      await this.load();
      if (!approved && this.webSaves && app.setupSection == null) void this.readLibrary('saved');
    } catch (e) {
      if (previous !== this.connection || n !== this.changing) return;
      if (codeOf(e) !== 'signed_out') { this.about = 'offline'; return; }
      await this.load(); this.about = null; this.signProblem = saySignIn('signed_out', '', this.site);
    }
  }
  /** The list from its first page, or the next one. */
  async search(next = false): Promise<void> {
    const n = ++this.asked; const page = next ? this.page + 1 : 1;
    this.abort?.abort(); this.abort = new AbortController();
    this.loading = true;
    if (!next) this.scroll = 0;
    try {
      const d = await app.client.sharedStyles({ q: this.q.trim() || undefined, kind: this.kind || undefined, pace: this.pace || undefined, screen: this.screen || undefined, sort: this.sort, page, shelves: page === 1 && this.asFound ? 1 : undefined }, this.abort.signal);
      if (n !== this.asked) return;
      const known = new Set(next ? this.styles?.map((s) => s.id) : []);
      this.styles = next ? [...(this.styles ?? []), ...d.styles.filter((s) => !known.has(s.id))] : d.styles;
      if (!next) this.shelves = d.shelves ?? [];
      this.page = d.page; this.more = d.more && d.page < 50; // a search for a screen reads on by itself
      this.copyOf = d.copy_of; this.copyBecause = d.copy_because ?? ''; this.listOld = d.list_old ?? null; this.trouble = null;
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
      notices.post({ key: `style:${h.profile}`, topic: 'styles', quiet: true, text: `Your taste ${h.profile} has a newer version.`, main: { label: 'See the update', run: () => { this.showUpdate = h.profile; app.go({ view: 'styles', section: h.style }); } } });
    }
  }
  /** The word beside a profile: what the last check found, against the version it has now. */
  news(profile: string): '' | 'Update' | 'Taken down' {
    const h = this.have.find((x) => x.profile === profile); const now = this.state?.profiles[profile];
    if (!h || !now) return '';
    return h.blocked ? 'Taken down' : (h.newest ?? 0) > Number(now.split('@')[1]) ? 'Update' : '';
  }
  clear(): void { this.q = ''; this.kind = ''; this.pace = ''; this.screen = ''; void this.search(); }

  isSaved(id: string): boolean { return !!this.saved?.some((s) => s.id === id); }
  async readSaved(): Promise<void> {
    const clicks = this.clicks;
    try { this.written = (await app.client.savedStyles()).styles; } catch { /* what was written last stays */ }
    if (clicks === this.clicks) this.saved = this.written; // asked for before a click, it knows nothing of that
  }
  private clicks = 0;
  /** The list as the server last gave it, without clicks that are still on their way. */
  private written: StyleCard[] = [];
  /** Keep a style for later, or take it out. The list on screen changes at once; what the server has counts when the last click is through. */
  save(style: StyleCard, on: boolean): Promise<void> {
    const mine = ++this.clicks;
    const others = (this.saved ?? []).filter((s) => s.id !== style.id);
    this.saved = on ? [style, ...others] : others;
    // one after the other, in the order somebody clicked
    this.saving = this.saving.then(async () => {
      try { this.written = (await app.client.saveStyle(style.id, on)).styles; } catch (e) { app.toast('error', on ? 'It could not be saved' : 'It is still saved', trouble(e).text); }
      if (mine === this.clicks) this.saved = this.written;
    });
    return this.saving;
  }

  /** Try the version of a style that is on the page, on the start of a project. A look that is under way ends. */
  async startTrial(style: string, take: string, seen: number): Promise<void> {
    this.turnOfLook++; clearTimeout(this.following);
    try { this.trial = await app.client.styleLook(style, take, seen); } finally { this.turnOfLook++; this.follow(); } // refused: the one before goes on
  }
  private follow(): void {
    clearTimeout(this.following);
    const now = this.trial;
    if (now?.state !== 'running') return;
    this.following = setTimeout(async () => {
      try { const next = await app.client.look(now.id); if (this.trial?.id === now.id) this.trial = next; } catch (e) {
        if (this.trial?.id === now.id && e instanceof ApiError && e.status === 404) this.trial = null; // another tab began one, or ended this
      }
      if (this.trial?.id === now.id) this.follow();
    }, 1000);
  }
  /** End it, and leave nothing of it. */
  async endTrial(): Promise<void> {
    const now = this.trial; this.turnOfLook++; this.trial = null; clearTimeout(this.following);
    if (now) try { await app.client.stopLook(now.id); } catch { /* it was over */ }
  }
  async turn(on: boolean): Promise<void> {
    try {
      ++this.reading;
      this.receive(await app.client.hubSwitch(on));
      if (!on) { this.clearPrivate(); this.signing = false; clearTimeout(this.timer); }
      this.styles = null; this.trouble = null;
      if (app.route.view === 'styles') await this.search();
    } catch (e) { app.error(e, 'Could not switch shared tastes'); }
  }

  /** What the menus of the shared styles say of the account; nothing on another device. */
  accountMenu(ask: () => void): { label: string; icon: string; run: () => void }[] {
    if (this.elsewhere) return [];
    if (!this.signedIn) return [{ label: 'Sign in', icon: 'person', run: () => { ask(); void this.signIn(); } }];
    return [{ label: 'Your account', icon: 'person', run: () => app.go({ view: 'settings', take: null, section: 'account' }) }, { label: `Sign out ${this.label}`, icon: 'close', run: () => void this.signOut() }];
  }
  async signIn(method: 'browser' | 'code' = 'browser', sessionOnly = false, replace = false): Promise<void> {
    if (this.starting || (this.signing && !replace) || this.elsewhere) return;
    // The sidebar opens the choice. Only pressing Unlock should prompt the operating system.
    if (!replace && (this.locked || this.state?.store_locked)) return;
    const n = ++this.changing;
    ++this.reading;
    clearTimeout(this.timer);
    const unlock = (this.locked || !!this.state?.store_locked) && !sessionOnly;
    this.starting = true; this.signing = true; this.signProblem = ''; this.signNote = ''; this.came = false; this.locked = false;
    try {
      const signin = await app.client.hubSignIn(method, sessionOnly, unlock);
      if (n !== this.changing) return;
      ++this.reading;
      if (this.state) this.state = { ...this.state, signin };
      else await this.load();
      watchSignIn();
      this.wait();
    } catch (e) {
      if (n !== this.changing) return;
      this.signing = false;
      this.locked = codeOf(e) === 'store_locked';
      this.signProblem = this.locked ? 'Rushes cannot open the credential store. Unlock it or sign in just for this session.' : this.why(e);
    } finally { if (n === this.changing) this.starting = false; }
  }
  private why(e: unknown): string {
    const code = codeOf(e); const t = trouble(e);
    return ['closed', 'unreachable', 'bad_answer'].includes(code) ? saySignIn(code, '', this.site) : `${t.title}. ${t.text}`;
  }
  private came = false;
  private wait(): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(async () => {
      const box = this.box(), n = this.changing;
      await this.load();
      if (!this.signing || n !== this.changing) return; // answered meanwhile
      if (this.state?.signin?.state === 'confirm' && !this.came) { this.came = true; comeForward(); }
      if (this.open) return this.wait();
      this.over(box);
    }, 2000);
  }
  /** Where the person signs in, as long as the keyboard is there. */
  private box(): Element | null | undefined { return document.activeElement?.closest('[aria-label="Sign in"]')?.parentElement; }
  private over(box: Element | null | undefined): void {
    const s = this.state?.signin;
    this.signing = false;
    if (this.signedIn && s?.state === 'done') {
      this.about = null; comeForward(); notices.post({ key: 'account-signin', tone: 'ok', text: `Signed in as ${this.label}` });
      if (this.webSaves && app.setupSection == null) void this.readLibrary('saved');
      void goOn(box);
      return;
    }
    this.locked = s?.why === 'store_locked';
    this.signProblem = s === null && this.state ? '' : saySignIn(s?.why, s?.message, this.site); // null: ended in another tab
  }
  /** Whether the account the site named is the person's own. Nothing was saved before; no gives the sign-in back. */
  async answer(yes: boolean): Promise<void> {
    const box = this.box(); const s = this.state?.signin;
    const n = ++this.changing;
    ++this.reading;
    clearTimeout(this.timer);
    try {
      const state = await app.client.hubSignInAnswer(yes, s?.handle, s?.attempt);
      if (n !== this.changing) return;
      this.receive(state);
    } catch (e) {
      if (n !== this.changing) return;
      await this.load();
      if (n !== this.changing) return;
      if (this.open) this.wait();
      else if (this.signedIn) this.over(box);
      else { this.signing = false; this.signProblem = this.why(e); }
      return;
    }
    if (yes) { this.over(box); return; }
    this.signing = false; this.signNote = `Nothing was saved, and ${this.site} was told to end this sign-in.`;
    if (this.state?.ending) this.signNote = `Nothing was saved. ${this.site} could not be told yet to end this sign-in; Rushes tells it the next time.`;
  }
  /** Leave the code alone: nothing is signed in, and the server stops waiting. */
  async cancelSignIn(): Promise<void> {
    ++this.changing; ++this.reading;
    clearTimeout(this.timer);
    const attempt = this.starting ? undefined : this.state?.signin?.attempt;
    this.starting = false; this.signing = false; this.signProblem = ''; this.locked = false;
    const n = this.changing;
    try {
      const state = await app.client.hubSignInAnswer(false, '', attempt);
      if (n === this.changing) this.receive(state);
    } catch { if (n === this.changing) await this.load(); }
  }
  async signOut(): Promise<void> {
    ++this.changing; ++this.reading;
    clearTimeout(this.timer);
    this.signing = false; this.starting = false;
    this.clearPrivate();
    try { await app.client.hubSignOut(); this.untold = true; await this.load(); this.about = null; this.signProblem = ''; if (!this.untold) app.toast('ok', 'Signed out'); } catch (e) { app.error(e, 'Could not sign out'); }
  }
}
function session(key: string): string { try { return sessionStorage.getItem(key) ?? ''; } catch { return ''; } }

export const hub = new Hub();
$effect.root(() => {
  $effect(() => {
    const take = app.route.take;
    if (!take || take === hub.openTake) return;
    hub.openTake = take;
    try { sessionStorage.setItem(OPEN, take); } catch { /* only for this page then */ }
  });
});
