// Setup, Hardware, Plugins, Updates and the storyboard observe one installation. It outlives all of these views.
import { app } from './app.svelte';
import { network } from './connection';
import type { Run } from './types';

const live = (run: Run) => ['running', 'checking', 'paused'].includes(run.state);

class Tools {
  plan = $state.raw<Awaited<ReturnType<typeof app.client.setupTools>>>();
  run = $state.raw<Run>();
  installing = $state(false);
  held = $state(false);
  result = $state('');
  failed = $state(false);
  log = $state('');
  plugin = $state.raw<Run['plugin']>();
  catalogue = $state.raw<Run['catalogue']>();
  runtimes = $state.raw<string[]>();
  revision = $state(0);
  private observed = '';
  private runtimeDone?: (ok: boolean) => void;
  get busy() { return this.installing || this.held; }
  get status() {
    if (this.held || this.run?.state === 'paused') return 'Installation paused.';
    if (this.installing) return 'Installing…';
    return !this.plan && !this.result ? 'Looking for optional tools…' : '';
  }

  async load() {
    try { this.plan = await app.client.setupTools(); }
    catch { this.result = 'The list of tools could not be loaded. You can go on without it.'; }
  }
  async control(action: 'pause' | 'resume' | 'cancel') {
    if (this.held && !this.installing) {
      this.held = false;
      if (action === 'resume') { void this.retry(); return; }
      this.result = 'Installation cancelled.';
      this.finishRuntimes(false);
      return;
    }
    if (!this.run) return;
    // Windows cannot suspend a process group. End this attempt, then ask for
    // the remaining tools on Resume. Completed tools stay installed.
    this.held = action === 'pause' && !app.caps.pause;
    try { this.run = await app.client.control(this.run.run_id, this.held ? 'cancel' : action); }
    catch (e) { this.held = false; app.error(e, 'Could not change the installation'); }
  }
  rejoin(runs: Run[]) {
    const job = runs.find(r => r.take === 'setup' && r.profile === 'tools' && live(r));
    if (job && job.run_id !== this.observed && !this.busy) {
      const ids = job.argv?.filter((_, i, argv) => argv[i - 1] === '--setup-runtime');
      void this.install(job, job.plugin, job.catalogue, ids?.length ? ids : undefined);
    }
  }
  retry() { return this.install(undefined, this.plugin, this.catalogue, this.runtimes); }
  installRuntimes(ids: string[]): Promise<boolean> {
    if (this.busy || !ids.length) return Promise.resolve(false);
    // Windows may cancel and restart this same request on pause. Keep its continuation until it ends.
    return new Promise(resolve => {
      this.runtimeDone = resolve;
      void this.install(undefined, undefined, undefined, ids);
    });
  }
  private finishRuntimes(ok: boolean) {
    this.runtimeDone?.(ok);
    this.runtimeDone = undefined;
  }
  installPlugin(id: string, action: 'install' | 'update' = 'install') {
    return this.install(undefined, { id, action });
  }
  update(id: string, revision: string, action: 'update' | 'undo' = 'update') {
    return this.install(undefined, undefined, { id, action, revision });
  }
  async install(existing?: Run, plugin?: Run['plugin'], catalogue?: Run['catalogue'], runtimes?: string[]) {
    if (this.busy) return;
    this.plugin = plugin;
    this.catalogue = catalogue;
    this.runtimes = runtimes;
    this.installing = true;
    this.failed = this.held = false;
    this.log = this.result = '';
    try {
      // A resume may have a different connection. Keep the original choice even if another
      // window has checked for newer releases while this job was paused.
      if (!existing && catalogue && !catalogue.revision) throw new Error('Review the versions in Settings, Updates.');
      let job = this.run = existing ?? await (catalogue ? app.client.applyUpdate(catalogue, network().offline)
        : plugin ? app.client.installPlugin(plugin.id, plugin.action) : app.client.installBest(runtimes));
      this.observed = job.run_id;
      while (live(job)) {
        job = this.run = await app.client.runInfo(job.run_id);
        this.log = job.stderr_tail?.trim() ?? '';
        if (live(job)) await new Promise(resolve => setTimeout(resolve, 1000));
      }
      if (job.state !== 'cancelled') this.held = false;
      if (!this.held) {
        this.failed = !['cancelled', 'done'].includes(job.state);
        this.result = job.state === 'cancelled' ? 'Installation cancelled.' : job.state === 'done' ? 'Installation complete.' : 'The installation did not finish. You can try again.';
        if (catalogue) {
          this.result = job.state === 'cancelled' ? 'Update cancelled.'
            : this.failed ? job.envelope?.error?.message || 'The update did not finish. Check the details below.'
            : catalogue.action === 'undo' ? 'Previous version restored.' : 'Update complete.';
        }
        this.log = this.log || job.envelope?.error?.message || '';
      }
      if (!runtimes && !catalogue && (this.plan || !plugin)) await this.load();
      if (runtimes && !this.held) this.finishRuntimes(job.state === 'done');
      return job.state;
    } catch (e) {
      this.held = false;
      this.failed = true;
      this.result = catalogue ? 'Rushes could not check the update.' : 'Rushes could not check the installation.';
      this.log = e instanceof Error ? e.message : '';
      if (runtimes) this.finishRuntimes(false);
    } finally { this.installing = false; this.run = undefined; this.revision++; }
  }
}
export const tools = new Tools();
