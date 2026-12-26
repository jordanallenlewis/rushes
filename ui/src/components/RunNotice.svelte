<script lang="ts">
  // One line under the header when another profile's run is live on this take, or when this run's profile is not
  // installed here (#352: the run shows read-only; re-running needs the profile).
  import { app } from '../lib/app.svelte';
  import { profileName } from '../lib/home';
  import { isWorking } from '../lib/runs';
  import type { Session } from '../lib/session.svelte';
  import type { TakeRuns } from '../lib/takeRuns.svelte';

  let { s, runs, profile }: { s: Session; runs: TakeRuns; profile: string } = $props();

  const other = $derived(runs.rows.find((r) => isWorking(r) && r.profile !== profile));
</script>

{#if s.profileMissing}
  <div class="notice" role="note" aria-label="Read-only run">
    <p><b>Read-only.</b> This run was made with the profile <b>{s.profileMissing.profile}</b>, which is not installed here. {s.profileMissing.fix.charAt(0).toUpperCase()}{s.profileMissing.fix.slice(1)}.</p>
  </div>
{/if}
{#if other && !s.active}
  <div class="notice live" role="status">
    <i class="dot"></i>
    <p>A run of this project is going with the profile <b>{profileName(other.profile)}</b>. This page shows <b>{profileName(profile)}</b>.</p>
    <button class="btn" onclick={() => app.go({ profile: other.profile, view: 'run' })}>Show the live run</button>
  </div>
{/if}

<style>
  .notice { display: flex; align-items: center; gap: 12px; margin: 0 24px 12px; padding: 8px 8px 8px 16px; border-radius: var(--r-md); border: 1px solid var(--c-line); background: var(--c-surface); font-size: var(--fs-sm); }
  .notice p { margin: 0; flex: 1; color: var(--c-muted); }
  .notice b { color: var(--c-text); font-weight: 600; }
  .notice .btn { min-height: 44px; }
  .live { border-color: var(--c-text); }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--c-text); box-shadow: 0 0 0 3px var(--c-hover); flex: none; }
</style>
