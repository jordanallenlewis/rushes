// Updates in the studio: which version runs, whether there is a newer one, and the cards about it.
//
// The desktop app finds, downloads, checks and installs an update by itself (desktop/src-tauri/src/update.rs). It gives
// this page a key at its start (`__RUSHES_UPDATES__`) and answers by calling `__RUSHES_UPDATE__` with data. The page asks
// by going to `/desktop/updates/<what>?key=<key>`, an address the app's window catches before anything is loaded: only the
// page in that window can ask, never a web page, another browser or a paired device. Without the app the engine asks
// GitHub (rushes.newest), and somebody updates by hand.
import type { PartAction } from './managed.svelte';
import { ApiError } from './api';
import { app } from './app.svelte';
import { rememberRow, rowSeen } from './capsSeen';
import { network, onNetworkChange } from './connection';
import { REPO_URL } from './home';
import { notices } from './notices.svelte';
import { ofBytes } from './noticeModel';
import { readJsonPref, readPref, writeJsonPref, writePref } from './prefs';
import { ago } from './runs';
import { shell } from './shell.svelte';
import { tools } from './tools.svelte';
import { failure, LEAVE, leaves, notesOf, offered, pageScript, plainVersion, standing, versionLine, workWords, type Catalogue, type ShellAsk, type Told, type UpdatePreference, type VersionState } from './updateModel';
import { whileVisible } from './whileVisible';

const SEEN = 'rushes.version.seen';
const LATER = 'rushes.update.later';
const UNTOLD = 'no-updates';
const LATER_S = 3 * 24 * 3600;
const LOOK_MS = 60_000;
const DAY_MS = 24 * 3600_000;
const WORK_MS = 3000;
/** Between two questions to the app: a second address would take the place of one that is still on its way. */
const GAP_MS = 400;
const ANSWER_MS = 12_000;

interface Bridge { __RUSHES_UPDATES__?: string; __RUSHES_UPDATE__?: (told: Told) => void }
const bridge = (): Bridge => window as unknown as Bridge;

export class Updates {
  here = $state.raw<VersionState | null>(null);
  /** This server does not tell versions (a hosted studio, or an engine from before this): there is nothing to show.
   *  Kept for the next visit, so the row is not drawn first and then taken away. */
  private untold = $state(rowSeen(UNTOLD));
  get shown(): boolean { return this.byApp || !this.untold; }
  told = $state.raw<Told | null>(null);
  checking = $state(false);
  catalogue = $state.raw<Catalogue | null>(null);
  checkingCatalogue = $state(false);
  changing = $state(false);
  problem = $state('');
  connection = $state.raw(network());
  private versionDue = 0;
  private attempt = 0;
  private reading = 0;
  private announced = '';
  private page: string | null = null;
  private queue: string[] = [];
  private asking: ReturnType<typeof setTimeout> | undefined;
  private waiting: ReturnType<typeof setTimeout> | undefined;
  private said = '';
  private quiet = false;
  /** How the questions leave the page; a test puts its own here. */
  go = (url: string): void => window.location.assign(url);

  get byApp(): boolean { return !!this.told && this.told.phase !== 'cannot'; }
  get oldPage(): boolean { return !!this.page && !!this.here?.page && this.page !== this.here.page; }
  /** The kinds of work a restart would end, by the engine's one answer. */
  private engineWork = $state.raw<readonly string[]>([]);
  installingPart = $state(false);
  get work(): readonly string[] {
    return this.installingPart && !this.engineWork.includes('download') ? [...this.engineWork, 'download'] : this.engineWork;
  }
  set work(value: readonly string[]) { this.engineWork = value; }
  get busy(): boolean { return this.work.length > 0; }
  get auto(): boolean {
    if (bridge().__RUSHES_UPDATES__ && !this.told) return false;
    return this.byApp ? this.told!.auto : !!this.here?.auto && this.told?.auto !== false;
  }
  /** Whether this page can look for updates, or the person has to go to the device or the app. */
  get able(): boolean { return this.byApp || (!!this.here?.here && this.here.method !== 'menu'); }
  get standing() { return standing(this.here, this.told, { checking: this.checking, oldPage: this.oldPage, work: this.work, ago }); }
  get offers() { return this.here?.here && this.catalogue?.owner ? this.catalogue.items.filter(offered) : []; }
  get line() {
    const line = this.here && versionLine(this.here, this.told, this.oldPage);
    return line && !line.news && this.offers.length ? { ...line, news: 'Updates available' } : line;
  }

  start(): () => void {
    this.page = pageScript();
    // The engine owns the daily limit across windows and restarts. While open, also keep a
    // local timer so that a busy or metered start can wait without a stream of requests.
    let closed = false;
    const daily = () => { if (!closed) void this.checkList(true); };
    const timer = setInterval(daily, LOOK_MS);
    let first = true;
    const local = async () => {
      await this.look();
      if (closed || !this.here) return;
      if (first || (!this.catalogue && this.problem)) void this.refreshCatalogue().then(daily);
      if (first) {
        first = false;
        this.installed();
        this.opened();
      } else if (Date.now() >= this.versionDue) void this.lookByItself();
    };
    const stops = [
      whileVisible(local, LOOK_MS),
      whileVisible(() => { if (this.waits) void this.lookAtWork(); }, WORK_MS),
    ];
    stops.push(onNetworkChange(() => {
      const { offline, metered } = this.connection;
      this.connection = network();
      if (offline && !this.connection.offline && Date.now() >= this.versionDue) void this.lookByItself(!this.versionDue);
      if ((offline || metered) && !this.connection.offline && !this.connection.metered) daily();
    }));
    void local();
    let hello: ReturnType<typeof setInterval> | undefined;
    if (bridge().__RUSHES_UPDATES__) {
      // Package-managed windows reuse the page when shown from the tray.
      const reopened = () => this.opened();
      const check = () => void this.check();
      window.addEventListener('rushes-reopened', reopened);
      window.addEventListener('rushes-check', check);
      stops.push(() => window.removeEventListener('rushes-reopened', reopened), () => window.removeEventListener('rushes-check', check));
      bridge().__RUSHES_UPDATE__ = (told) => this.hear(told);
      let left = 5;
      this.ask('hello');
      hello = setInterval(() => { if (this.told || !--left) clearInterval(hello); else this.ask('hello'); }, 3000);
    }
    return () => {
      closed = true;
      for (const stop of stops) stop();
      clearInterval(timer);
      clearInterval(hello);
      clearTimeout(this.asking);
      clearTimeout(this.waiting);
      delete bridge().__RUSHES_UPDATE__;
    };
  }

  async look(): Promise<void> {
    try {
      this.here = { ...(await app.client.engine()), why: this.here?.why ?? null };
      this.tells(true);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) this.tells(false); // anything else: one that restarts now
    }
  }
  private tells(on: boolean): void {
    this.untold = !on;
    rememberRow(UNTOLD, !on);
  }
  /** Whether it matters what goes on: only while an update could be installed. */
  get waits(): boolean { return this.byApp && ['available', 'downloading', 'ready', 'waiting', 'soon', 'failed'].includes(this.told!.phase); }
  async lookAtWork(): Promise<void> {
    let kinds: string[];
    try { kinds = (await app.client.going()).work.map((w) => w.kind); } catch { return; }
    if (kinds.join() !== this.engineWork.join()) this.work = kinds;
  }
  // The desktop welcome screen has already asked before it starts the studio.
  get ready(): boolean { return !!bridge().__RUSHES_UPDATES__ || app.updateChecksReady; }
  opened(): void {
    void this.lookByItself(true);
    void this.checkList(true);
  }
  private async lookByItself(opening = false): Promise<void> {
    if (!this.ready || this.byApp || !this.auto || !this.able || this.connection.offline) return;
    try {
      const found = await app.client.checkUpdates(true, opening);
      if (this.auto) this.here = found; // a late reply cannot turn the switch back on
    } catch { /* the next look */ }
    finally { this.versionDue = Date.now() + DAY_MS; }
  }

  /** Read only this computer, including the last verified list when disconnected. */
  async refreshCatalogue(): Promise<void> {
    if (!this.here?.here || this.oldPage || this.checkingCatalogue || this.changing) return;
    const mine = ++this.reading;
    try {
      const list = await app.client.catalogue();
      if (mine === this.reading) { this.catalogue = list; this.problem = ''; }
    } catch (e) {
      if (mine === this.reading && !(e instanceof ApiError && e.status === 404)) {
        this.problem = 'Rushes could not read the list on this computer.';
      }
    }
  }
  private async checkList(auto: boolean): Promise<void> {
    if (!this.catalogue?.owner || !this.here?.here || !this.able || this.oldPage || this.checkingCatalogue || this.changing) return;
    this.connection = network();
    if (this.connection.offline) return;
    if (auto) {
      const last = Math.max(this.attempt, (this.catalogue.attempted ?? this.catalogue.checked ?? 0) * 1000);
      if (!this.ready || !this.auto || this.connection.metered || tools.busy || shell.running.length || shell.doing || this.installingPart || (this.waits && this.busy) ||
        (last && Date.now() - last < DAY_MS)) return;
    }
    this.reading++;
    this.checkingCatalogue = true;
    try {
      this.catalogue = await app.client.checkCatalogue(auto, this.connection);
      // A paired job can start after the local idle check. If the engine declined,
      // it returns its previous attempt time and the timer will try again when idle.
      this.attempt = 0;
      this.problem = '';
    } catch {
      this.attempt = Date.now();
      this.problem = 'The check did not finish. Your current versions still work.';
    } finally { this.checkingCatalogue = false; }
  }
  async prefer(id: string, action: UpdatePreference): Promise<void> {
    if (!this.catalogue?.owner || this.checkingCatalogue || this.changing || tools.busy) return;
    this.changing = true;
    this.reading++;
    try { this.catalogue = await app.client.updatePreference(id, action); }
    catch (e) { app.error(e, 'Could not save that choice'); }
    finally { this.changing = false; }
  }

  // ---- what the person asks for
  async check(): Promise<void> {
    if (this.checking || !this.able || this.connection.offline) return;
    this.checking = true;
    try {
      if (!this.catalogue) await this.refreshCatalogue();
      if (this.byApp) {
        this.ask('check');
        await this.checkList(false);
      } else {
        const [found] = await Promise.all([app.client.checkUpdates(), this.checkList(false)]);
        this.here = { ...found, auto: this.here?.auto ?? found.auto };
      }
    } catch (e) { app.error(e, 'Could not check for updates'); }
    finally { this.checking = false; }
  }
  install(): void {
    const t = this.told;
    if (!t || !this.byApp) return;
    // shown at once; the app says how it really goes
    this.told = { ...t, asked: true, later: false, phase: 'checking', done: 0, total: 0 };
    this.ask('install');
    this.expect();
  }
  stop(): void { this.ask('stop'); }
  reload(): void { window.location.reload(); }
  later(): void {
    if (this.byApp) {
      this.told = { ...this.told!, later: true };
      return this.ask('later');
    }
    if (this.here?.newest) writeJsonPref(LATER, { version: this.here.newest, until: Math.round(Date.now() / 1000) + LATER_S });
  }
  async setAuto(on: boolean): Promise<void> {
    if (this.told) {
      this.told = { ...this.told, auto: on };
      this.ask(on ? 'auto-on' : 'auto-off');
      if (this.byApp) return;
    }
    await this.setEngineAuto(on);
  }
  /** The app looks at once: for the newest nightly, or for the release to go back to. */
  setNightly(on: boolean): void {
    if (!this.told) return;
    this.told = { ...this.told, nightly: on };
    this.ask(on ? 'nightly-on' : 'nightly-off');
  }
  private async setEngineAuto(on: boolean): Promise<void> {
    try { this.here = await app.client.autoUpdates(on); } catch (e) { return app.error(e, 'Could not change that'); }
    if (on) this.opened();
  }

  // ---- the desktop app
  part(action: PartAction): void { this.enqueue('parts/' + action); }
  private ask(what: ShellAsk): void { this.enqueue('updates/' + what); }
  // The window catches both kinds of navigation. Two at once would lose the first one.
  private enqueue(what: string): void {
    if (!this.queue.includes(what)) this.queue.push(what);
    if (this.asking) return;
    const next = () => {
      const one = this.queue.shift();
      const key = bridge().__RUSHES_UPDATES__;
      if (!one || !key) return void (this.asking = undefined);
      this.asking = setTimeout(next, GAP_MS);
      this.go(`/desktop/${one}?key=${encodeURIComponent(key)}`);
    };
    next();
  }
  hear(told: Told): void {
    clearTimeout(this.waiting);
    const news = told.phase !== this.told?.phase;
    const before = this.told;
    this.told = told;
    // A packaged app may have a menu but rely on the engine for checks. Respect
    // either saved opt-out on startup, then mirror an explicit change in the menu.
    if (told.phase === 'cannot' && before && before.auto !== told.auto) void this.setEngineAuto(told.auto);
    else if (told.auto && !before?.auto) {
      this.opened();
    }
    if (news && this.waits) void this.lookAtWork();
  }
  /** Never "Installing" for ever: when the app says nothing, say so. */
  private expect(): void {
    clearTimeout(this.waiting);
    this.waiting = setTimeout(() => {
      if (this.told) this.told = { ...this.told, phase: 'failed', during: 'install', why: 'The app did not answer. Quit Rushes and open it again.' };
    }, ANSWER_MS);
  }

  // ---- the cards
  /** After an update, once: that it worked. The first version somebody runs is no news. */
  private installed(): void {
    const now = this.here?.version;
    if (!now || this.oldPage) return;
    const seen = readPref(SEEN);
    if (seen === now) return;
    writePref(SEEN, now);
    if (seen) notices.post({ key: 'installed', topic: 'updates', tone: 'ok', text: `Rushes ${now} is installed.`, link: { label: "What's new", href: this.here!.notes } });
  }
  /** Keep the card in step with the state. Called in an effect: it reads all it depends on. */
  tell(): void {
    const offers = this.offers;
    const key = offers.map(o => `${o.id}@${o.version}`).join();
    if (this.announced !== key) {
      this.announced = key;
      if (!offers.length) notices.withdraw('catalogue');
      else notices.post({
        key: 'catalogue', topic: 'updates', quiet: true,
        text: offers.length === 1 ? `An update is available for ${offers[0].name}.` : `${offers.length} updates are available.`,
        main: { label: 'View updates', run: () => app.go({ view: 'settings', section: 'updates' }) },
      });
    }
    const t = this.told; const v = this.here; const work = this.work;
    // the settings page says all of this itself: there it only goes to the list
    const quiet = app.route.view === 'settings' && app.route.section === 'updates';
    const once = `${this.oldPage}/${t?.phase}/${t?.next}/${t?.later}/${t?.asked}/${t?.automatic}/${work}/${t?.why}/${t?.done}/${t?.total}/${t?.seconds}/${v?.newest}/${v?.newer}/${this.auto}/${this.ready}`;
    // going to that page takes the card along into the list, and leaving it brings the card back; nothing new is said
    const moved = once === this.said;
    if (moved && quiet === this.quiet) return;
    this.said = once;
    this.quiet = quiet;
    if (this.oldPage) {
      notices.post({ key: 'update', weight: 'card', topic: 'updates', title: 'Reload to finish the update', text: `Rushes ${v!.version} runs now. This page is from before it.`, main: { label: 'Reload', run: () => this.reload() }, later: { label: 'Later', run: () => undefined } });
      return;
    }
    if (t && this.byApp) return this.tellByApp(t, work, quiet, moved);
    if (!v?.newer || !v.newest || !this.auto || !v.here || !this.ready) return notices.withdraw('update');
    const later = readJsonPref<{ version?: string; until?: number }>(LATER, {});
    if (later.version === v.newest && (later.until ?? 0) > Date.now() / 1000) return;
    notices.post({
      key: 'update', weight: 'card', topic: 'updates', quiet, title: `Rushes ${v.newest} is out`, text: v.command || v.summary || v.how,
      link: { label: "What's new", href: v.url }, main: { label: 'How to update', run: () => app.go({ view: 'settings', section: 'updates' }) }, later: { label: 'Later', run: () => this.later() },
    });
  }
  private tellByApp(t: Told, work: readonly string[], quiet: boolean, moved: boolean): void {
    const busy = work.length > 0;
    const words = workWords(work);
    const after = `It installs when ${words.when}.`;
    const next = t.next ? plainVersion(t.next) : '';
    const base = { key: 'update', topic: 'updates' as const, quiet };
    const link = next ? { label: "What's new", href: notesOf(next) } : undefined;
    const back = leaves(t);
    const main = { label: busy ? `Update when ${words.when}` : back ? 'Go back and restart' : 'Update and restart', run: () => this.install() };
    const later = { label: 'Later', run: () => this.later() };
    if (t.phase !== 'soon') notices.withdraw('update-soon');
    switch (t.phase) {
      case 'checking':
        if (!t.asked) return;
        return void notices.post({ ...base, weight: 'progress', title: 'Checking for updates', text: 'Looking for the newest version of Rushes.', progress: { done: 0, total: 0, text: '' } });
      case 'ready':
        if (t.later) return notices.withdraw('update');
        return void notices.post({ ...base, weight: 'card', title: `Rushes ${next} is ready`, text: t.summary ?? (busy ? after : 'Restarting takes a moment.'), link, main, later });
      case 'available':
        if (t.later || (!t.asked && !t.automatic)) return notices.withdraw('update');
        return void notices.post({ ...base, weight: 'card', title: back ? `Go back to Rushes ${next}` : `Rushes ${next} is available`, text: back ? LEAVE : t.summary ?? 'It downloads, then Rushes restarts.', link, main, later });
      case 'downloading':
        if (!t.asked) return;
        return void notices.post({ ...base, weight: 'progress', title: `Downloading Rushes ${next}`, text: busy ? after : 'Then Rushes restarts.', progress: { done: t.done, total: t.total, text: ofBytes(t.done, t.total) } });
      case 'waiting':
        return void notices.post({ ...base, weight: 'progress', title: `The update waits for ${words.it}`, text: 'Then Rushes restarts.', main: { label: 'Do not wait', run: () => this.stop() } });
      case 'soon':
        notices.withdraw('update');
        return void notices.post({ ...base, key: 'update-soon', weight: 'progress', title: 'Everything has finished', text: `Rushes restarts in ${t.seconds} s to update.`, main: { label: 'Not now', run: () => this.stop() } });
      case 'installing':
        return void notices.post({ ...base, weight: 'progress', title: `Installing Rushes ${next}`, text: 'It restarts in a moment.', progress: { done: 0, total: 0, text: '' } });
      case 'failed': {
        if (t.later) return notices.withdraw('update');
        if (!t.asked && t.during !== 'install') return;
        const again = { label: 'Try again', run: () => (t.during === 'check' ? this.check() : this.install()) };
        return void notices.post({ ...base, weight: 'card', tone: 'error', ...failure(t), main: again, later, ...(t.during === 'check' ? {} : { link: { label: 'Release page', href: `${REPO_URL}/releases/latest` } }) });
      }
      case 'newest':
        notices.withdraw('update');
        if (t.asked && !quiet && !moved) notices.post({ tone: 'ok', topic: 'app', text: t.why ?? `Rushes ${plainVersion(t.version)} is the newest version.` });
        return;
      default:
    }
  }
}

export const updates = new Updates();
