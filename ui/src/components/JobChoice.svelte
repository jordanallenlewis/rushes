<script lang="ts">
  import ProductLogo from './ProductLogo.svelte';
  // Which service helps with which editing job: one mode, the services you allow, the frame permission, and per job an
  // exception. Nothing is sent until it is saved here.
  import { untrack } from 'svelte';
  import type { AiServices } from '../lib/types';
  import { app } from '../lib/app.svelte';
  import { serviceName, serviceProduct } from '../lib/aiServices';

  let { routing, reload }: { routing: NonNullable<AiServices['routing']>; reload: () => Promise<void> } = $props();
  const uid = $props.id();
  const initial = untrack(() => $state.snapshot(routing));
  let mode = $state(initial.mode || 'local');
  let services = $state(initial.services);
  let frames = $state(initial.frames);
  let pins = $state(initial.pins);
  let saving = $state(false);
  // what the server has: a choice that differs is said until it is saved, because nothing is sent before that
  const now = () => JSON.stringify([mode, frames, mode === 'local' ? [] : [...services].sort(), Object.entries(pins).sort()]);
  let kept = $state(untrack(now));
  const dirty = $derived(now() !== kept);
  const modes = [
    { id: 'local', name: 'This computer only', about: 'A local model helps. Nothing is sent anywhere.' },
    { id: 'first', name: 'This computer first', about: 'A service you allow helps with the hard jobs when this computer cannot.' },
    { id: 'best', name: 'Best available', about: 'Each job goes to the service that measured best at it, among those you allow. Until you measure them, this computer comes first.' },
  ];
  const outside = $derived(routing.available.filter((s) => s !== 'local'));
  const label = (id: string) => id.startsWith('cli:') ? `${serviceName(id)} · program`
    : id === 'openai-compatible' ? serviceName(id) : `${serviceName(id)} · online service`;
  const offered = (job: { services: string[] }) => job.services.filter((s) => s === 'local' || (mode !== 'local' && services.includes(s)));

  async function save() {
    saving = true;
    const allowed = mode === 'local' ? [] : services;
    // a choice that is no longer offered goes to off, never to another service
    const selected = Object.fromEntries(Object.entries(pins).map(([key, value]) =>
      [key, ['auto', 'off', 'local', ...allowed].includes(value) ? value : 'off']));
    try {
      await app.client.aiChoose('jobs', undefined, { mode, frames, services: allowed, pins: selected });
      pins = selected;
      kept = now();
      await reload();
      app.toast('ok', 'Job choices saved');
    } catch (e) { app.error(e, 'Could not save job choices'); }
    finally { saving = false; }
  }
</script>

<section class="jobs" aria-labelledby="{uid}-title">
  <h2 id="{uid}-title">Who helps with each job</h2>
  <div role="radiogroup" aria-labelledby="{uid}-title">
    {#each modes as m (m.id)}
      <label class="set-row pick">
        <input type="radio" name="{uid}-mode" bind:group={mode} value={m.id} aria-label={m.name} aria-describedby="{uid}-{m.id}" disabled={saving} />
        <span class="set-what"><span>{m.name}</span><small id="{uid}-{m.id}">{m.about}</small></span>
      </label>
    {/each}
  </div>
  {#if mode !== 'local'}
    <div class="set-row services">
      <div class="set-what"><span id="{uid}-allow">Services you allow</span><small>They receive the text of the jobs below, never sound. Your account limits and charges apply.</small></div>
      <div class="allow" role="group" aria-labelledby="{uid}-allow">
        {#each outside as service (service)}
          <label><input type="checkbox" bind:group={services} value={service} disabled={saving} /><ProductLogo id={serviceProduct(service)} size={18} />{label(service)}</label>
        {:else}<small>None yet. Sign in to a program or choose an API below first.</small>{/each}
      </div>
    </div>
  {/if}
  <div class="set-row">
    <div class="set-what"><span id="{uid}-frames">Allow frames</span><small id="{uid}-frames-about">For all tastes that use these settings. Draft review and thumbnail judging can use video frames. A service outside this computer gets them only after every frame was scanned for private text.</small></div>
    <button type="button" class="switch" role="switch" aria-checked={frames} aria-labelledby="{uid}-frames" aria-describedby="{uid}-frames-about" disabled={saving} onclick={() => (frames = !frames)}></button>
  </div>
  <details>
    <summary>Choose per job</summary>
    {#each routing.jobs as job (job.id)}
      <div class="set-row">
        <div class="set-what"><label for="{uid}-{job.id}">{job.label}</label><small id="{uid}-{job.id}-sends">Uses {job.sends.join(' and ')}{job.hard ? '. A hard job' : ''}</small></div>
        <select class="input" id="{uid}-{job.id}" aria-describedby="{uid}-{job.id}-sends" value={pins[job.id] ?? job.default} disabled={saving} onchange={(e) => (pins[job.id] = e.currentTarget.value)}>
          <option value="auto">Automatic</option>
          {#each offered(job) as service (service)}
            <option value={service}>{service === 'local' ? 'This computer only' : `${serviceName(service)} first`}</option>
          {/each}
          <option value="off">Off</option>
        </select>
      </div>
    {/each}
  </details>
  <div class="keep"><button type="button" class="btn" disabled={saving} onclick={save}>{saving ? 'Saving…' : 'Save job choices'}</button><span role="status">{dirty && !saving ? 'Not saved yet. Your old choices are still in use.' : ''}</span></div>
</section>

<style>
  .jobs { margin-bottom: var(--s-6); }
  h2 { font-size: var(--fs-md); }
  .pick { cursor: pointer; justify-content: flex-start; }
  input { accent-color: var(--c-text); margin: 0; flex: none; }
  .allow { display: grid; flex-shrink: 0; gap: var(--s-2); }
  .allow label { display: flex; align-items: center; gap: var(--s-3); }
  @media (max-width: 760px) {
    .services { display: grid; gap: var(--s-3); }
    .allow label { min-height: var(--h-md); }
  }
  small { color: var(--c-muted); font-size: var(--fs-sm); }
  summary { cursor: pointer; padding: var(--s-4) 0; }
  .keep { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); margin-top: var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); }
</style>
