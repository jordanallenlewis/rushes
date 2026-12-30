<script lang="ts" module>
  import { app } from '../lib/app.svelte';
  import { shell } from '../lib/shell.svelte';
  import type { Run } from '../lib/types';

  // Setup and Hardware share one job. Closing either view leaves the installer running.
  const uses: Record<string, string> = {
    deepfilternet: 'Reduces background noise in speech.',
    hyperframes: 'Renders animated titles and overlays.',
    cinetic: 'Draws motion graphics for the edit.',
    earshot: 'Recognises sounds such as laughter and applause.',
    'ffmpeg-normalize': 'Evens out the volume.',
    'flux2-klein': 'Makes pictures locally for a scene.',
  };
  const live = (run: Run) => ['running', 'checking', 'paused'].includes(run.state);

  class Tools {
    plan = $state.raw<Awaited<ReturnType<typeof app.client.setupTools>>>();
    run = $state.raw<Run>();
    installing = $state(false);
    held = $state(false);
    result = $state('');
    failed = $state(false);
    log = $state('');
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
        if (action === 'resume') return this.install();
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
    async install(existing?: Run) {
      if (this.installing) return;
      this.installing = true;
      this.failed = this.held = false;
      this.log = this.result = '';
      try {
        let job = this.run = existing ?? await app.client.installBest();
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
        await this.load();
      } catch (e) {
        this.held = false;
        this.failed = true;
        this.result = 'Rushes could not check the installation.';
        this.log = e instanceof Error ? e.message : '';
      } finally { this.installing = false; this.run = undefined; }
    }
  }
  export const tools = new Tools();
</script>

<script lang="ts">
  import { onMount } from 'svelte';
  import ThinBar from './ThinBar.svelte';

  const paused = $derived(tools.held || tools.run?.state === 'paused');
  onMount(() => {
    const running = shell.runs.find(r => r.take === 'setup' && r.profile === 'tools' && live(r));
    if (running) void tools.install(running);
    void tools.load();
  });
</script>

<h3>Optional downloads</h3>
{#if tools.plan?.items.length}
  <ul>
    {#each tools.plan.items as item (item.id)}
      <li>{item.name} · {item.size} · {item.licence}
        <small>{item.id.startsWith('birefnet-') ? 'Separates a person from the background.' : uses[item.id] ?? ''}</small>
      </li>
    {/each}
  </ul>
{:else if tools.plan && !tools.plan.guides.length && !tools.result && !tools.installing && !tools.held}
  <p>The available tools are installed.</p>
{/if}
{#if tools.installing || tools.held}
  <ThinBar label="First-choice tools" {paused} text={tools.held ? 'Paused. The current tool may start again when you resume.' : paused ? 'Installation paused.' : 'Installing the selected tools.'} />
  {#if tools.run || tools.held}
    <button class="btn" disabled={tools.held && tools.installing} onclick={() => tools.control(paused ? 'resume' : 'pause')}>{paused ? 'Resume' : 'Pause'}</button>
    <button class="btn ghost" onclick={() => tools.control('cancel')}>Cancel</button>
  {/if}
{:else if tools.plan?.items.length}
  <button class="btn" onclick={() => tools.install()}>{tools.failed ? 'Try again' : 'Install first-choice tools'}</button>
{/if}
{#each tools.plan?.guides ?? [] as guide}<p>{guide}</p>{/each}
<p role="status">{tools.result}</p>
{#if tools.log}
  <details open={tools.failed}>
    <summary>Details</summary>
    <pre>{tools.log}</pre>
  </details>
{/if}

<style>
  h3 { font-size: var(--fs-md); margin: var(--s-4) 0; }
  ul { margin: var(--s-2) 0 var(--s-4); padding-left: var(--s-6); }
  small, p, pre { display: block; color: var(--c-muted); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  li, p:not(:empty), button { margin-block: var(--s-2); }
  summary { cursor: pointer; }
  pre { white-space: pre-wrap; user-select: text; max-height: 9em; overflow: auto; }
</style>
