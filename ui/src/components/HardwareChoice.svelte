<script lang="ts">
  import type { Hardware, HardwareChoice } from '../lib/types';
  import { hasGpu, programsText, workerState } from '../lib/setup';
  import { WORKERS_DOCS_URL } from '../lib/home';
  import Icon from './Icon.svelte';

  let { hw, choice = $bindable(), onchange = () => {} }: { hw: Hardware; choice: HardwareChoice; onchange?: () => void } = $props();
  const uid = $props.id();
  const used = $derived(hw.gpus.find((g) => g.usable));
  const others = $derived(hw.gpus.filter((g) => !g.usable));
  const worker = $derived(workerState(hw));
  const programs = $derived(programsText(hw));
  function set(next: Partial<HardwareChoice>) { choice = { ...choice, ...next }; onchange(); }
</script>

<ul class="devices panel" class:choices={hasGpu(hw) || hw.worker}>
  {#if hasGpu(hw)}
    <li class="device" data-device="gpu">
      <label class="pick">
        <input type="checkbox" checked={choice.gpu} aria-describedby="{uid}-gpu" onchange={(e) => set({ gpu: e.currentTarget.checked })} />
        <span class="name">{used?.name ?? 'The GPU you chose'}</span>
        {#if used?.memory_gb}<span class="dim num">{used.memory_gb} GB</span>{/if}
      </label>
      {#if hw.gpu.missing}
        <p class="warn" id="{uid}-gpu"><Icon name="warn" size={14} />{hw.gpu.missing} Runs stop at the start until it is back or you turn it off here.</p>
      {:else}
        <p class="about" id="{uid}-gpu">Runs the models and the video export. Much faster than the CPU.</p>
      {/if}
      {#if choice.gpu && !hw.gpu.missing}
        <fieldset aria-describedby="{uid}-res">
          <legend>Reserve it for Rushes</legend>
          <label><input type="radio" name="{uid}-reserve" checked={choice.reserve === 'run'} onchange={() => set({ reserve: 'run' })} />While a run is active</label>
          <label><input type="radio" name="{uid}-reserve" checked={choice.reserve === 'studio'} onchange={() => set({ reserve: 'studio' })} />For as long as the studio is open</label>
          <p class="about" id="{uid}-res">This keeps other Rushes runs off the GPU. Other programs can still use it.</p>
        </fieldset>
      {/if}
      {#if programs}<p class="warn" data-testid="gpu-programs"><Icon name="warn" size={14} />{programs}</p>{:else if hw.gpu.available && !hw.programs.known}<p class="about">This GPU's driver does not say which other programs use its memory.</p>{/if}
    </li>
  {/if}
  {#if hw.worker}
    <li class="device" data-device="worker">
      <label class="pick">
        <input type="checkbox" checked={choice.worker} aria-describedby="{uid}-worker" onchange={(e) => set({ worker: e.currentTarget.checked })} />
        <span class="name">{hw.worker.name || 'Worker'}</span>
        {#if hw.worker.memory_gb}<span class="dim num">{hw.worker.memory_gb} GB</span>{/if}
        <span class="badge {worker.tone}">{worker.text}</span>
      </label>
      <p class="about" id="{uid}-worker">A worker on another computer{#if hw.worker.address}, at <span class="mono">{hw.worker.address}</span>{/if}. It gets the footage its models need. Rushes does not reserve it.</p>
      {#if hw.worker.state === 'missing' && hw.worker.why}<p class="warn"><Icon name="warn" size={14} />{hw.worker.address ? `It did not answer: ${hw.worker.why}` : hw.worker.why}</p>{/if}
    </li>
  {/if}
  <li class="device" data-device="cpu">
    <p class="pick"><span class="name">CPU</span><span class="dim num">{hw.cpu.cores} cores</span><span class="badge">Always used</span></p>
  </li>
  {#each others as g (g.id)}
    <li class="device" data-device={g.id}>
      <p class="pick"><span class="name">{g.name}</span>{#if g.memory_gb}<span class="dim num">{g.memory_gb} GB</span>{/if}<span class="badge">Not used for models</span></p>
      <p class="about">{g.why}</p>
    </li>
  {/each}
</ul>
{#if !hw.worker}
  <details class="add"><summary>Use a GPU in another computer</summary><p>Start a Rushes worker there, set its address here in <span class="mono">RUSHES_REMOTE_URL</span>, then start the studio again. <a href={WORKERS_DOCS_URL} target="_blank" rel="noopener noreferrer">How to add a worker</a></p></details>
{/if}

<style>
  .devices { list-style: none; margin: 0; padding: 0; }
  .device { display: grid; gap: var(--s-8); padding: var(--s-16) var(--s-24); }
  .device + .device { border-top: 1px solid var(--c-line); }
  .pick { display: flex; align-items: center; gap: var(--s-8); flex-wrap: wrap; }
  label.pick { cursor: pointer; }
  .name { font-weight: 600; overflow-wrap: anywhere; }
  input { width: 18px; height: 18px; flex: none; margin: 0; accent-color: var(--c-accent); cursor: pointer; }
  .dim, .about, .add { color: var(--c-muted); }
  .about { overflow-wrap: anywhere; }
  /* the names line up, with or without a checkbox */
  .device:has(input[type='checkbox']) > :is(.about, .warn, fieldset), .choices > .device:not(:has(input)) > p { margin-left: 26px; }
  fieldset { border: 0; margin: 0; padding: var(--s-8) 0 0; display: grid; gap: var(--s-8); min-width: 0; }
  legend { padding: 0; font-weight: 500; float: left; }
  fieldset > label { display: flex; align-items: center; gap: var(--s-8); cursor: pointer; }
  .warn { display: flex; align-items: start; gap: var(--s-8); color: var(--c-warning); }
  .warn :global(svg) { flex: none; margin-top: 3px; }
  .badge { border: 1px solid var(--c-line); border-radius: var(--r-pill); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-sm); padding: 2px var(--s-8); }
  .badge.ready { color: var(--c-success); }.badge.warn { display: inline; color: var(--c-warning); }
  .add { margin-top: var(--s-16); }
  .add summary { cursor: pointer; width: fit-content; list-style: none; }
  .add summary::after { content: ' ▾'; }
  .add[open] summary::after { content: ' ▴'; }
  .add p { margin-top: var(--s-8); }
  .add a { color: var(--c-text); }
  @media (pointer: coarse) {
    label { min-height: 44px; }
    .add summary { padding: var(--s-8) 0; }
    .device:has(input) { gap: var(--s-4); padding-top: var(--s-4); }
    fieldset { gap: 0; }
  }
  @media (max-width: 600px) { .device { padding: var(--s-16); } }
</style>
