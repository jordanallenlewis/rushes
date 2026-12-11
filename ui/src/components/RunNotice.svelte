<script lang="ts">
  // One line under the header when another profile's run is live on this take.
  import { app } from '../lib/app.svelte';
  import type { Session } from '../lib/session.svelte';
  import type { TakeRuns } from '../lib/takeRuns.svelte';

  let { s, runs, profile }: { s: Session; runs: TakeRuns; profile: string } = $props();

  const other = $derived(runs.rows.find((r) => r.running && r.profile !== profile));
</script>

{#if other && !s.active}
  <div class="notice live" role="status">
    <i class="dot"></i>
    <p>A run is going on this take with <b>{other.profile}</b>. This page shows <b>{profile}</b>.</p>
    <button class="btn" onclick={() => app.go({ profile: other.profile, view: 'run' })}>Show the live run</button>
  </div>
{/if}

<style>
  .notice { display: flex; align-items: center; gap: 12px; margin: 0 24px 12px; padding: 8px 8px 8px 16px; border-radius: var(--r-lg, var(--r-md)); border: 1px solid var(--c-line); background: var(--c-surface); font-size: var(--fs-sm); }
  .notice p { margin: 0; flex: 1; color: var(--c-muted); }
  .notice b { color: var(--c-text); font-weight: 600; }
  .notice .btn { min-height: 44px; }
  .live { border-color: var(--c-running); }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--c-running); box-shadow: 0 0 0 3px var(--c-running-tint); flex: none; }
</style>
