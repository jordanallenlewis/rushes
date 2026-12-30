// Setup and Tasks follow the same server jobs. Leaving either view only detaches the progress reader.
import { untrack } from 'svelte';
import { app } from './app.svelte';
import { network, onNetworkChange } from './connection';
import type { FirstSetup, JobReferences } from './firstSetup';
import { amount, keyOf, pick, picked, type Advice, type InstallProgress, type ModelOption, type Picks, type SetupPick } from './localModels';
import { products } from './logos';
import { active as installing, managed, names } from './managed.svelte';
import { pluginNames } from './plugins';
import type { ProfileDraft } from './profileStyle';
import { tools } from './tools.svelte';
import type { Plugin } from './types';
import { updates } from './updates.svelte';

type Control = 'pause' | 'resume' | 'cancel';
type Transfer = {
  id: string; name: string; product?: string; state: string; size: number; done: number; message?: string;
  pause?: boolean; resume?: boolean; control?: (action: Control) => Promise<unknown> | void;
};
type Selected = { job: string; title: string; option: ModelOption; use: boolean };
type Approval = SetupPick & { runtimes?: string[] };

export function modelSource(option: ModelOption) {
  if (option.source === 'huggingface.co' || (!option.source && option.engine === 'asr/faster-whisper')) {
    return products.huggingface.name;
  }
  return option.source || 'Rushes catalogue';
}

export function planRows(advice: Advice | undefined, picks: Picks, skipped: readonly string[]) {
  const selected: Selected[] = [];
  const blocked = [];
  for (const row of advice?.rows ?? []) {
    if (!row.enabled || skipped.includes(row.job)) continue;
    let option = picked(row, picks) ?? advice?.packages?.previews?.[row.job];
    if (picks[row.job] && (!option || keyOf(option) !== picks[row.job])) {
      blocked.push({ title: row.title, job: row.job, why: 'Your choice changed. Choose the model and computer again.' });
      continue;
    }
    // No suggestion grants access to a helper. Keep an explicit pin and ask its owner first.
    if (!picks[row.job] && row.origin === 'automatic' && option && option.computer !== 'local') {
      option = row.options.find(o => o.computer === 'local') ?? option;
    }
    if (!option || option.can_try === false || (option.computer !== 'local' && !picks[row.job])) {
      const why = option?.computer && option.computer !== 'local'
        ? 'Choose this computer under Change to ask its owner.' : row.reason || 'Check the tools on this computer.';
      blocked.push({ title: row.title, job: row.job, why });
    } else {
      selected.push({ job: row.job, title: row.title, option, use: !!picks[row.job] && (!row.current || keyOf(row.current) !== keyOf(option)) });
    }
  }
  const packages = advice?.packages;
  const runtimes = (packages?.runtimes ?? []).filter(r =>
    selected.some(s => s.option.computer === 'local' && r.jobs.includes(s.job)));
  const groups = (advice?.devices ?? []).map(device => {
    const rows = selected.filter(s => s.option.computer === device.id);
    const files = [...new Map(rows.map(s => [s.option.revision, s.option])).values()];
    const toolsSize = device.id === 'local' ? runtimes.reduce((n, r) => n + r.size, 0) : 0;
    const extra = files.reduce((n, o) => n + o.extra, toolsSize);
    const disk = files.reduce((n, o) => n + o.disk, toolsSize);
    return { ...device, rows, extra, disk, short: Math.max(0, disk - device.disk) };
  }).filter(d => d.rows.length || !d.online);
  const missing = blocked.filter(b => packages?.jobs.includes(b.job));
  const unavailable = [...new Set(blocked.filter(b => !missing.includes(b)).map(b => b.why))];
  return { selected, groups, blocked, missing, unavailable, runtimes };
}

export function combined(rows: Transfer[]) {
  // A model shared by two jobs or a desktop heartbeat is still just one transfer.
  const files = new Map<string, Transfer>();
  for (const row of rows) {
    const previous = files.get(row.id);
    if (!previous || previous.done < row.done) files.set(row.id, row);
  }
  const items = [...files.values()];
  return {
    items,
    total: items.reduce((n, r) => n + Math.max(r.size, 0), 0),
    done: items.reduce((n, r) => n + Math.max(0, Math.min(r.done, r.size)), 0),
    unknown: items.some(r => !r.size && r.state !== 'testing'),
  };
}

export class SetupDownloads {
  profile = $state('talking-head');
  advice = $state.raw<Advice>();
  picks = $state.raw<Picks>({});
  skipped = $state.raw<string[]>([]);
  requested = $state.raw<ReturnType<typeof pick>[]>([]);
  progress = $state.raw<InstallProgress>({ work: [] });
  checking = $state(false);
  sending = $state(false);
  problem = $state('');
  connection = $state.raw(network());
  private draft: ProfileDraft | null = null;
  private generation = 0;
  private pollId = 0;
  private observers = 0;
  private timer?: ReturnType<typeof setTimeout>;
  private approved = $state.raw<Approval[]>([]);
  private decided = false;
  private installingTools?: Promise<boolean>;
  private retryTools?: string[];
  plugins = $state.raw<Plugin[]>([]);
  checkingPlugins = $state(false);
  installingPlugins = $state(false);
  private cancelPlugins = false;

  rows = $derived(planRows(this.advice, this.picks, this.skipped));
  get count() { return this.rows.selected.filter(s => !s.option.installed).length; }
  get canInstall() { return !!this.rows.runtimes.length; }
  get installing() { return tools.busy && !!tools.runtimes; }
  get desktop() { return managed.parts?.job; }
  get ffmpeg() {
    const job = this.desktop;
    return job?.part === 'ffmpeg' && installing(job) ? Math.max(0, job.total - job.done) : 0;
  }
  get bytes() { return this.rows.groups.reduce((n, d) => n + d.extra, this.ffmpeg); }
  get size() { return amount(this.bytes); }
  get estimate() { return this.estimateWith(0); }
  estimateWith(pluginBytes: number, speech = true) {
    const local = this.ffmpeg + pluginBytes;
    const longest = Math.max(local, ...(speech ? this.rows.groups.map(d => d.extra + (d.id === 'local' ? local : 0)) : []));
    const seconds = longest / 1e7 + 35;
    return seconds < 60 ? 'Under a minute' : 'About ' + Math.max(1, Math.round(seconds / 60)) + ' min';
  }
  get offline() { return this.connection.offline; }
  get metered() { return this.connection.metered; }
  get active() { return this.installingPlugins || this.sending || (this.checking && !!this.requested.length) || this.bar.items.length > 0; }
  get paused() { return this.bar.items.some(t => t.state === 'paused' || t.state === 'waiting'); }
  get failures() { return this.progress.work.filter(t => t.setup && t.state === 'failed' && this.approved.some(p =>
    p.job === t.job && p.computer === t.computer && p.revision === t.revision)); }

  /** Capture what was on screen, before saving a taste or starting other async work. */
  approval(withHelpers = false): Approval[] {
    if (this.checking) return [];
    return this.rows.selected.flatMap(({ job, option, use }) => {
      if (option.computer !== 'local' && !withHelpers) return [];
      const runtimes = this.rows.runtimes.filter(r => r.jobs.includes(job)).map(r => r.id);
      return [{ ...pick(job, option), extra: option.extra, use, ...(runtimes.length ? { runtimes } : {}) }];
    });
  }

  /** Keep identities and explicit picks, never a byte allowance or transfer credentials. */
  references(selection: SetupPick[]): JobReferences {
    const jobs = selection.map(({ job, model, computer, revision }) => ({
      job, model, computer, revision, ...(this.picks[job] ? { picked: true } : {}),
    }));
    return { jobs, skipped: [...this.skipped] };
  }

  restore(journal: FirstSetup) {
    this.retryTools = undefined;
    const answer = journal.choices?.speech?.state;
    const saved = answer === 'saved';
    const jobs = saved && Array.isArray(journal.jobs) ? journal.jobs : [];
    this.picks = Object.fromEntries(jobs.filter(j => j.picked).map(j => [j.job, [j.computer, j.model, j.revision].join('|')]));
    this.skipped = saved && Array.isArray(journal.skipped) ? [...journal.skipped] : [];
    this.requested = jobs.map(({ job, model, computer, revision }) => ({ job, model, computer, revision }));
    this.approved = [];
    this.problem = '';
    this.decided = !!answer && !jobs.length;
    this.update(this.progress);
  }

  defer() {
    this.retryTools = undefined;
    this.decided = true;
    this.approved = [];
    this.requested = [];
    this.problem = '';
  }

  async plan(profile = 'talking-head', draft: ProfileDraft | null = null) {
    if (!app.caps.local_models) return;
    const id = ++this.generation;
    this.profile = profile || 'talking-head';
    this.draft = draft;
    this.checking = true;
    try {
      const advice = await app.client.localModels(this.profile, draft ? { preview: draft } : undefined);
      if (this.generation === id) this.accept(advice);
    } catch {
      if (this.generation === id) {
        this.advice = undefined;
        this.problem = 'Could not check these models. You can still play the example.';
      }
    } finally {
      if (this.generation === id) this.checking = false;
    }
  }

  accept(advice: Advice) {
    this.advice = advice;
    if (!this.approved.length) this.problem = '';
    if (advice.work) this.update({ ...this.progress, work: advice.work });
  }

  private update(data: InstallProgress) {
    this.progress = data;
    if (this.decided) return;
    // A page reload attaches to the current server batch. Normal model tests carry no setup approval.
    const approved = data.work.flatMap(t => t.setup && t.revision && t.extra != null && (
      !this.requested.length || this.requested.some(p => p.job === t.job && p.computer === t.computer && p.revision === t.revision)
    ) ? [{
      job: t.job, computer: t.computer, model: t.model, revision: t.revision, use: t.intent === 'use', extra: t.extra,
    }] : []);
    if (approved.length) {
      this.decided = true;
      this.approved = approved;
      if (!this.requested.length) this.requested = approved.map(({ job, model, computer, revision }) => ({ job, model, computer, revision }));
    }
  }

  refresh() { return this.plan(this.profile, this.draft); }

  /** Adding the runtimes alone never approves weights, a paired computer or the optional plugin bundle. */
  installMissing() {
    this.retryTools = this.rows.runtimes.map(r => r.id);
    return this.prepare(this.retryTools, false);
  }

  private prepare(ids: string[], retry: boolean) {
    if (this.installingTools) return this.installingTools;
    if (!ids.length) return Promise.resolve(false);
    if (tools.busy) {
      this.problem = 'Another installation is running. Try again when it finishes.';
      return Promise.resolve(false);
    }
    this.problem = '';
    const { offline, metered } = network();
    if (offline || (metered && !retry)) {
      this.problem = offline ? 'Connect to the internet to install these tools.' : 'Downloads are waiting on this metered connection.';
      return Promise.resolve(false);
    }
    this.installingTools = tools.installRuntimes(ids).then(async ok => {
      if (ok) {
        await this.refresh();
        if (this.advice && !this.rows.runtimes.some(r => ids.includes(r.id))) { this.retryTools = undefined; return true; }
        this.problem = 'Rushes could not find the new tools. Restart Rushes and check again.';
      } else this.problem = tools.result;
      return false;
    }).finally(() => { this.installingTools = undefined; });
    return this.installingTools;
  }

  async start(picks = this.approval(), profile = this.profile, retrying = false) {
    if (this.sending || !app.caps.local_models) return;
    this.problem = '';
    this.retryTools = undefined;
    this.decided = true;
    this.approved = picks;
    if (!retrying) this.requested = picks.map(({ job, model, computer, revision }) => ({ job, model, computer, revision }));
    if (!picks.length) return;
    this.profile = profile || 'talking-head';
    this.draft = null;
    const connection = network();
    const needsNetwork = picks.some(p => p.extra > 0 || p.runtimes?.length);
    if (needsNetwork && (connection.offline || (connection.metered && !retrying))) {
      this.problem = connection.offline ? 'You are offline. Try again when connected.' : 'Downloads are waiting on this metered connection.';
      // A local trial needs neither the publisher nor a paired computer.
      picks = picks.filter(p => p.extra === 0 && p.computer === 'local' && !p.runtimes?.length);
      if (!picks.length) return;
    }
    if (this.progress.work.some(t => t.active) || this.progress.preparation || this.progress.speech || this.progress.hub) {
      if (picks.every(p => this.progress.work.some(t => t.setup && t.job === p.job && t.computer === p.computer && t.revision === p.revision))) return;
      this.problem = 'Another installation is running. Try again when it finishes.';
      return;
    }
    const runtimes = [...new Set(picks.flatMap(p => p.runtimes ?? []))];
    if (runtimes.length) {
      const approved = this.approved;
      if (!await this.prepare(runtimes, retrying) || approved !== this.approved) return;
      this.approved = picks = picks.map(({ runtimes: _, ...p }) => p);
      // Only the originally approved identities and byte limits can go to the model installer.
      if (network().offline || (network().metered && !retrying)) {
        this.problem = 'The connection changed. Check it before continuing.';
        return;
      }
    }
    this.sending = true;
    ++this.pollId;
    ++this.generation;
    this.checking = false;
    try {
      const result = await app.client.localModels(profile, { intent: 'setup', picks });
      this.accept(result);
    } catch (e) {
      this.problem = e instanceof Error ? e.message : 'The download could not start. Try again.';
    } finally {
      this.sending = false;
      this.schedule();
    }
  }

  retry() {
    if (this.retryTools) return this.prepare(this.retryTools, true);
    if (!this.approved.length) return this.refresh();
    const pending = this.approved.filter(p => !this.progress.work.some(t =>
      t.state === 'passed' && p.job === t.job && p.computer === t.computer && p.revision === t.revision));
    return this.start(pending, this.profile, true);
  }

  /** The installer can outlive the sheet. A reopened sheet reads the same verified inventory. */
  acceptPlugins(data: Awaited<ReturnType<typeof app.client.plugins>>) {
    this.plugins = data.owner ? data.plugins : data.plugins.map(p => ({
      ...p, setup_eligible: false, setup_reason: 'Only the owner can change plugins on this computer.',
    }));
  }

  async checkPlugins() {
    this.checkingPlugins = true;
    try { this.acceptPlugins(await app.client.plugins()); }
    catch { this.plugins = []; }
    finally { this.checkingPlugins = false; }
  }

  /** The supervised installer has one slot. Let any approved runtimes finish first.
   * Refresh the receipts before the example checks any plugin, even after a failed install. */
  async installPlugins(pending: Plugin[]) {
    if (this.installingPlugins || !pending.length) return;
    this.installingPlugins = true;
    this.cancelPlugins = false;
    try {
      if (this.installingTools) await this.installingTools;
      for (const plugin of pending) {
        const connection = network();
        if (this.cancelPlugins || connection.offline || connection.metered || tools.busy) break;
        if (await tools.installPlugin(plugin.id) === 'cancelled') break;
      }
      await this.checkPlugins();
    } finally { this.installingPlugins = false; }
  }

  /** Poll only from open views. The server keeps the queue and owns pause, disk checks and partial files. */
  watch() {
    this.observers++;
    this.connection = network();
    const stop = onNetworkChange(() => { this.connection = network(); });
    if (this.observers === 1) void this.poll();
    return () => {
      stop();
      if (--this.observers === 0) {
        ++this.pollId;
        clearTimeout(this.timer);
      }
    };
  }

  private schedule() {
    clearTimeout(this.timer);
    if (this.observers && app.caps.local_models) this.timer = setTimeout(() => this.poll(), this.active ? 700 : 3000);
  }

  private async poll() {
    const id = ++this.pollId;
    if (!app.caps.local_models) return;
    try {
      const data = await app.client.get<InstallProgress>('api/local-models', { progress: 'setup' });
      if (this.pollId !== id || !Array.isArray(data.work)) return;
      const finished = this.progress.work.some(t => t.active) && !data.work.some(t => t.active);
      this.update(data);
      if (finished && this.advice) void this.refresh();
    } catch {
      // A missed poll says nothing about the work. Leave the last reading in place.
    } finally { if (this.pollId === id) this.schedule(); }
  }

  bar = $derived.by(() => {
    const items: Transfer[] = [];
    const { work, preparation, speech, hub } = this.progress;
    const keys = new Set<string>();
    for (const t of work) {
      if (!t.active && !work.some(w => w.active)) break;
      const size = t.extra ?? t.size ?? 0;
      const done = Math.max(0, (t.done ?? 0) - ((t.size ?? size) - size));
      const key = t.computer + '/' + (t.download || t.id);
      const first = !keys.has(key) && t.active;
      if (first) keys.add(key);
      if (!t.active && !size) continue;
      const source = this.rows.selected.find(s => s.job === t.job && s.option.revision === t.revision)?.option;
      const hubModel = source && modelSource(source) === products.huggingface.name;
      items.push({
        id: t.computer + '/' + (t.revision || t.model), state: t.state,
        name: (hubModel ? products.huggingface.name + ' · ' : '') + t.name + ' · ' + t.where,
        product: hubModel ? 'huggingface' : undefined,
        message: t.message, size, done, pause: first && t.state === 'downloading', resume: first && t.manual,
        control: first ? control => app.client.localModels(this.profile, { id: t.id, control }) : undefined,
      });
    }
    if (preparation) {
      items.push({
        id: preparation.key, name: 'Tools on this computer', state: preparation.state, message: preparation.message,
        done: preparation.done, size: preparation.total, pause: preparation.state === 'downloading', resume: preparation.manual,
        control: a => app.client.changeParts(a === 'cancel' ? { stop: true } : { pause: a === 'pause' }),
      });
    }
    if (speech) {
      items.push({
        ...speech, product: 'huggingface', name: products.huggingface.name + ' · Speech model', size: speech.size ?? 0,
        pause: speech.state === 'downloading', resume: speech.state === 'paused',
        control: control => app.client.localModels(this.profile, { speech: speech.id, control }),
      });
    }
    if (hub) {
      items.push({
        ...hub, product: 'huggingface', name: products.huggingface.name + ' · ' + hub.where,
        pause: hub.state === 'downloading', resume: hub.state === 'paused',
        control: action => app.client.hubModel(this.profile, { id: hub.id, action }),
      });
    }
    const part = this.desktop;
    if (part && installing(part)) {
      items.push({
        id: 'desktop/' + part.part, name: names[part.part], state: part.state, message: part.message,
        size: part.total, done: part.done, pause: part.state === 'downloading', resume: part.state === 'paused',
        control: a => managed.ask(a),
      });
    }
    if (tools.busy) {
      const held = tools.held || tools.run?.state === 'paused';
      const product = tools.plugin?.id;
      items.push({ id: 'tools', product, name: tools.runtimes ? 'Tools on this computer' : pluginNames.get(product ?? '') ?? 'Optional tools', state: held ? 'paused' : 'installing',
        message: tools.held ? 'When you resume, unfinished tools will start over.' : tools.status,
        size: 0, done: 0, pause: !held, resume: held, control: a => tools.control(a) });
    }
    const update = updates.told;
    if (update?.phase === 'downloading') {
      items.push({ id: 'updates', name: 'Rushes update', state: 'downloading', size: update.total ?? 0, done: update.done });
    }
    return combined(items);
  });

  async control(action: Control) {
    if (this.sending) return;
    if (action === 'cancel') this.cancelPlugins = true;
    this.sending = true;
    ++this.pollId;
    this.problem = '';
    const controls = this.bar.items.filter(t => t.control && (action === 'cancel' || t[action]));
    try {
      await Promise.all(controls.map(t => t.control!(action)));
    } catch { this.problem = 'A download changed. Check the details and try again.'; }
    finally { this.sending = false; void this.poll(); }
  }

  observe() { return untrack(() => this.watch()); }
}

export const downloads = new SetupDownloads();
