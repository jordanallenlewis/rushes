// Setup, Hardware, Plugins and the storyboard observe one installation. It outlives all of these views.
import { app } from './app.svelte';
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
  revision = $state(0);
  private observed = '';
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
      if (action === 'resume') return this.retry();
      this.result = 'Installation cancelled.';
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
    if (job && job.run_id !== this.observed && !this.busy) void this.install(job, job.plugin);
  }
  retry() { return this.install(undefined, this.plugin); }
  installPlugin(id: string, action: 'install' | 'update' = 'install') {
    return this.install(undefined, { id, action });
  }
  async install(existing?: Run, plugin?: Run['plugin']) {
    if (this.busy) return;
    this.plugin = plugin;
    this.installing = true;
    this.failed = this.held = false;
    this.log = this.result = '';
    try {
      let job = this.run = existing ?? await (plugin ? app.client.installPlugin(plugin.id, plugin.action) : app.client.installBest());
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
        this.log = this.log || job.envelope?.error?.message || '';
      }
      if (this.plan || !plugin) await this.load();
    } catch (e) {
      this.held = false;
      this.failed = true;
      this.result = 'Rushes could not check the installation.';
      this.log = e instanceof Error ? e.message : '';
    } finally { this.installing = false; this.run = undefined; this.revision++; }
  }
}
export const tools = new Tools();
