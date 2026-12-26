<script lang="ts" module>
  import type { JobChoice } from '../lib/types';
  import { app } from '../lib/app.svelte';
  import { SaveLatest } from '../lib/saveLatest';

  // one for the whole app: a choice that is still on its way when the page is left stays the older one
  const saver = new SaveLatest<JobChoice>((jobs) => app.client.aiChoose('jobs', undefined, jobs));
  /** One service for every job was chosen instead. */
  export const dropChoices = () => saver.drop();
</script>

<script lang="ts">
  // Which service helps with which editing job: one mode, the services you allow, the frame permission, and per job an
  // exception. Every choice is saved as it is made, and the row that changed says so.
  //
  // Invariants
  // - Nothing is allowed by accident: only a service whose box is ticked now is sent, and "This computer only" clears the
  //   boxes. Test: ai-services.spec.ts "a mode alone allows no service".
  // - A choice per job that is no longer offered counts as off, never as another service.
  import { untrack } from 'svelte';
  import type { AiServices } from '../lib/types';
  import { serviceName } from '../lib/aiServices';
  import type { SaveState } from '../lib/saveLatest';

  let { routing, onsaved }: { routing: NonNullable<AiServices['routing']>; onsaved: () => void } = $props();
  const uid = $props.id();
  const unsaved = saver.waiting; // chosen before this page was left
  const initial = untrack(() => ({ ...$state.snapshot(routing), ...unsaved }));
  let mode = $state(initial.mode || 'local');
  let services = $state(initial.services);
  let frames = $state(initial.frames);
  let pins = $state(initial.pins);
  /** Whether the choices per job count already, or one service still does every job. */
  let active = $state(!!initial.mode);
  let told = $state<{ row: string; state: SaveState } | null>(unsaved ? { row: `mode-${unsaved.mode}`, state: 'again' } : null);
  const hear = (row: string) => (state: SaveState) => {
    told = { row, state };
    if (state !== 'saved') return;
    onsaved();
    gone = setTimeout(() => (told = null), 4000);
  };
  let gone: ReturnType<typeof setTimeout> | undefined;
  if (unsaved) saver.follow(hear(`mode-${unsaved.mode}`));
  const modes = [
    { id: 'local', name: 'This computer only', about: 'A model server on this computer helps. Nothing is sent anywhere.' },
    { id: 'first', name: 'This computer first', about: 'A service you allow helps with the hard jobs when this computer cannot.' },
    { id: 'best', name: 'Best available', about: 'Each job goes to the service that measured best at it, among those you allow. Until you measure them, this computer comes first.' },
  ];
  const outside = $derived(routing.available.filter((s) => s !== 'local'));
  const allowed = $derived(mode === 'local' ? [] : services);
  const offered = (job: { services: string[] }) => job.services.filter((s) => s === 'local' || allowed.includes(s));
  const counts = (pin: string) => (['auto', 'off', 'local', ...allowed].includes(pin) ? pin : 'off');

  function save(row: string) {
    active = true;
    clearTimeout(gone);
    saver.save({ mode, frames, services: [...allowed], pins: Object.fromEntries(Object.entries(pins).map(([k, v]) => [k, counts(v)])) }, hear(row));
  }
  function choose(id: string) {
    if (id === mode && active) return;
    mode = id;
    if (id === 'local') services = [];
    save(`mode-${id}`);
  }
  function allow(service: string, on: boolean) {
    services = on ? [...services, service] : services.filter((s) => s !== service);
    save('allow');
  }
  const WORDS: Record<SaveState, string> = { saving: '', saved: 'Saved', again: 'Not saved. Trying again' };
</script>

{#snippet word(row: string)}{#if told?.row === row && told.state !== 'saving'}<span class="told {told.state}" aria-hidden="true">{WORDS[told.state]}</span>{/if}{/snippet}

<section class="jobs" aria-labelledby="{uid}-title">
  <h3 id="{uid}-title">Who helps with each job</h3>
  <div role="radiogroup" aria-labelledby="{uid}-title">
    {#each modes as m (m.id)}
      <label class="set-row pick">
        <input type="radio" name="{uid}-mode" checked={mode === m.id} value={m.id} onclick={() => choose(m.id)} aria-label={m.name} aria-describedby="{uid}-{m.id}" />
        <span class="set-what"><span>{m.name}{@render word(`mode-${m.id}`)}</span><small id="{uid}-{m.id}">{m.about}</small></span>
      </label>
    {/each}
  </div>
  {#if mode !== 'local'}
    <div class="set-row">
      <div class="set-what"><span><span id="{uid}-allow">Services you allow</span>{@render word('allow')}</span><small>They receive the text of the jobs below, never sound. Your account limits and charges apply.</small></div>
      <div class="allow" role="group" aria-labelledby="{uid}-allow">
        {#each outside as service (service)}
          <label><input type="checkbox" value={service} checked={services.includes(service)} onchange={(e) => allow(service, e.currentTarget.checked)} /> {serviceName(service)}</label>
        {:else}<small>None yet. Sign in to a program or choose an API below first.</small>{/each}
      </div>
    </div>
  {/if}
  <div class="set-row">
    <div class="set-what"><span><span id="{uid}-frames">Allow frames</span>{@render word('frames')}</span><small id="{uid}-frames-about">Draft review and thumbnail judging look at pictures from your video. A service outside this computer gets them only after every frame was scanned for private text.</small></div>
    <button type="button" class="switch" role="switch" aria-checked={frames} aria-labelledby="{uid}-frames" aria-describedby="{uid}-frames-about" onclick={() => { frames = !frames; save('frames'); }}></button>
  </div>
  <details>
    <summary>Choose per job</summary>
    {#each routing.jobs as job (job.id)}
      <div class="set-row">
        <div class="set-what"><span><label for="{uid}-{job.id}">{job.label}</label>{@render word(`job-${job.id}`)}</span><small id="{uid}-{job.id}-sends">Uses {job.sends.join(' and ')}{job.hard ? '. A hard job' : ''}</small></div>
        <select class="input" id="{uid}-{job.id}" aria-describedby="{uid}-{job.id}-sends" value={job.id in pins ? counts(pins[job.id]) : job.default} onchange={(e) => { pins[job.id] = e.currentTarget.value; save(`job-${job.id}`); }}>
          <option value="auto">Automatic</option>
          {#each offered(job) as service (service)}
            <option value={service}>{service === 'local' ? 'This computer only' : `${serviceName(service)} first`}</option>
          {/each}
          <option value="off">Off</option>
        </select>
      </div>
    {/each}
  </details>
  <p class="sr-only" role="status">{told ? WORDS[told.state] : ''}</p>
</section>

<style>
  .jobs { margin-bottom: var(--s-6); }
  h3 { font-size: var(--fs-md); }
  .pick { cursor: pointer; justify-content: flex-start; }
  input { accent-color: var(--c-text); margin: 0; flex: none; }
  .allow { display: grid; gap: var(--s-2); }
  .allow label { display: flex; align-items: center; gap: var(--s-3); }
  small { color: var(--c-muted); font-size: var(--fs-sm); }
  summary { cursor: pointer; padding: var(--s-4) 0; }
  /* in the line of the name: nothing moves when it comes */
  .told { margin-left: var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); line-height: 1; }
  .again { color: var(--c-warning); }
</style>
