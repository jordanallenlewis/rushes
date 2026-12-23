<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { stageDevices } from '../lib/stageDevices.svelte';
  import type { CopilotLevel } from '../lib/types';
  import Select from './Select.svelte';

  // `compact`: the agent panel's header, where the select stands alone and says what it does in its tooltip.
  let { take, profile, level = $bindable('off'), compact = false }: { take: string; profile: string; level?: CopilotLevel; compact?: boolean } = $props();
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
  const help = $derived(
    failed ? 'Couldn’t check services. The co-pilot stays off.'
    : available === null ? 'Checking services…'
    : !available ? 'Allow a service or local model in Settings → AI services.'
    : level === 'off' ? 'No co-pilot requests.'
    : level === 'advise' ? 'Review suggestions before applying them.'
    : 'Applies changes automatically. Undo individual changes in Review.');
</script>

{#if compact}
  <Select aria-label="Co-pilot" title="Co-pilot for the next run. {help}" value={level} disabled={!available}
    onchange={e => stageDevices.setCopilot(take, e.currentTarget.value as CopilotLevel)}>
    <option value="off">Co-pilot off</option>
    <option value="advise">Co-pilot advises</option>
    <option value="run-it">Co-pilot edits</option>
  </Select>
{:else}
  <div class="choice">
    <label>Co-pilot
      <Select value={level} disabled={!available} aria-describedby="copilot-help"
        onchange={e => stageDevices.setCopilot(take, e.currentTarget.value as CopilotLevel)}>
        <option value="off">Off</option>
        <option value="advise">Advise</option>
        <option value="run-it">Run it</option>
      </Select>
    </label>
    <span id="copilot-help" class="muted">{help}</span>
  </div>
{/if}

<style>
  .choice, label { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3); }
  .choice { padding-block: var(--s-3); }
  label { font-weight: 600; }
  span { font-size: var(--fs-sm); }
</style>
