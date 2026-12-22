<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { stageDevices } from '../lib/stageDevices.svelte';
  import type { CopilotLevel } from '../lib/types';

  let { take, profile, level = $bindable('off') }: { take: string; profile: string; level?: CopilotLevel } = $props();
  let available = $state<boolean | null>(null);
  let failed = $state(false);
  $effect(() => {
    let current = true;
    available = null;
    failed = false;
    app.client.copilotAvailable(profile).then(result => {
      if (current) available = result.copilot === true;
    }).catch(() => { if (current) failed = true; });
    return () => { current = false; };
  });
  $effect(() => { level = available ? stageDevices.chosen[take]?.copilot ?? 'off' : 'off'; });
</script>

<div class="choice">
  <label>Co-pilot
    <select class="input" value={level} disabled={!available} aria-describedby="copilot-help"
      onchange={e => stageDevices.setCopilot(take, e.currentTarget.value as CopilotLevel)}>
      <option value="off">Off</option>
      <option value="advise">Advise</option>
      <option value="run-it">Run it</option>
    </select>
  </label>
  <span id="copilot-help" class="muted">
    {#if failed}Couldn’t check services. The co-pilot stays off.
    {:else if available === null}Checking services…
    {:else if !available}Allow a service or local model in Settings → AI services.
    {:else if level === 'off'}No co-pilot requests.
    {:else if level === 'advise'}Review suggestions before applying them.
    {:else}Applies changes automatically. Undo individual changes in Review.{/if}
  </span>
</div>

<style>
  .choice, label { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3); }
  .choice { padding-block: var(--s-3); }
  label { font-weight: 600; }
  select { width: auto; }
  span { font-size: var(--fs-sm); }
</style>
