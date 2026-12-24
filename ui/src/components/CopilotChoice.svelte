<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { stageDevices } from '../lib/stageDevices.svelte';
  import type { CopilotLevel } from '../lib/types';
  import Select from './Select.svelte';

  const client = app.client; // of the device this project is on, also when the page has moved on meanwhile

  let { take, profile, level = $bindable('off'), named = true }: { take: string; profile: string; level?: CopilotLevel; /** false: the list around it already shows the name. */ named?: boolean } = $props();
  let available = $state<boolean | null>(null);
  let failed = $state(false);
  $effect(() => {
    let current = true;
    available = null;
    failed = false;
    client.copilotAvailable(profile).then(result => {
      if (current) available = result.copilot === true;
    }).catch(() => { if (current) failed = true; });
    return () => { current = false; };
  });
  $effect(() => { level = available ? stageDevices.chosen[take]?.copilot ?? 'off' : 'off'; });
  const help = $derived(
    failed ? 'Couldn’t check services. The co-pilot stays off.'
    : available === null ? 'Checking services…'
    : !available ? 'Allow a service or local model in Settings → AI services.'
    : level === 'off' ? 'The co-pilot can suggest changes or apply them on the next run.'
    : level === 'advise' ? 'Review suggestions before applying them.'
    : 'Applies changes automatically. Undo individual changes in Review.');
</script>

<div class="choice">
  <label><span class:sr-only={!named} class="what">Co-pilot</span>
    <Select value={level} disabled={!available} aria-describedby="copilot-help"
      onchange={e => stageDevices.setCopilot(take, e.currentTarget.value as CopilotLevel)}>
      <option value="off">Off</option>
      <option value="advise">Advise</option>
      <option value="run-it">Run it</option>
    </Select>
  </label>
  <span id="copilot-help" class="muted">{help}</span>
</div>

<style>
  .choice, label { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3); }
  .choice { padding-block: var(--s-3); }
  label { font-weight: 600; }
  span { font-size: var(--fs-sm); }
  .what { font-size: inherit; }
</style>
