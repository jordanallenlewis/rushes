<script lang="ts">
  // The devices Rushes may use, one 40 px row each: its name, its memory, what it is doing now, and a switch.
  // For the first run and the settings page.
  import type { Hardware, HardwareChoice } from '../lib/types';
  import { gpuLine, hasGpu, programsText, workerState } from '../lib/setup';
  import { WORKERS_DOCS_URL } from '../lib/home';
  import Icon from './Icon.svelte';

  // `more`: "More options" starts open (the settings page). `pairs`: the page around it can add a computer by itself, so
  // the way through a setting is not told a second time here.
  let { hw, choice = $bindable(), onchange = () => {}, more = false, pairs = false, setup = false }: { hw: Hardware; choice: HardwareChoice; onchange?: () => void; more?: boolean; pairs?: boolean; setup?: boolean } = $props();
  const uid = $props.id();
  const used = $derived(hw.gpus.find((g) => g.usable));
  const others = $derived(hw.gpus.filter((g) => !g.usable));
  const worker = $derived(workerState(hw));
  const gpu = $derived(gpuLine(hw));
  const canReserve = $derived(hasGpu(hw) && choice.gpu && !hw.gpu.missing);
  // svelte-ignore state_referenced_locally
  const startOpen = more || choice.reserve === 'studio';
  function set(next: Partial<HardwareChoice>) { choice = { ...choice, ...next }; onchange(); }
</script>

<ul class="devices">
  {#if hasGpu(hw)}
    <li class="device" data-device="gpu">
      <div class="row">
        <span class="name" id="{uid}-gpu">{used?.name ?? 'The GPU you chose'}</span>
        {#if used?.memory_gb}<span class="dim num">{used.memory_gb} GB</span>{/if}
        <span class="live {gpu.tone}" id="{uid}-gpu-now" data-testid={gpu.tone === 'busy' ? 'gpu-programs' : undefined} title={programsText(hw) || undefined}>{gpu.text}</span>
        <button class="switch" role="switch" aria-checked={choice.gpu} aria-labelledby="{uid}-gpu" aria-describedby="{uid}-gpu-now {uid}-gpu-about" onclick={() => set({ gpu: !choice.gpu })}></button>
      </div>
      <p class="about" id="{uid}-gpu-about">
        {#if hw.gpu.missing}<span class="warn"><Icon name="warn" size={12} />{hw.gpu.missing} Runs stop at the start until it is back or you turn it off here.</span>
        {:else if !choice.gpu}Off: the models and the export run on the CPU, which takes longer.
        {:else}{used?.does_text ?? 'Runs models and exports video'}. Reserved for Rushes while a run is active; other programs can still use it.{#if gpu.tone === 'busy'}{' '}Rushes never closes another program, so close it yourself if you want the room.{:else if hw.gpu.available && !hw.programs.known}{' '}This GPU's driver does not say which other programs use its memory.{/if}{/if}
      </p>
    </li>
  {/if}
  {#if hw.worker}
    <li class="device" data-device="worker">
      <div class="row">
        <span class="name" id="{uid}-worker">{hw.worker.name || hw.worker.address || 'No address set'}</span>
        {#if hw.worker.memory_gb}<span class="dim num">{hw.worker.memory_gb} GB</span>{/if}
        <span class="live {worker.tone}" id="{uid}-worker-now">{worker.text}</span>
        <button class="switch" role="switch" aria-checked={choice.worker} aria-labelledby="{uid}-worker" aria-describedby="{uid}-worker-now {uid}-worker-about" onclick={() => set({ worker: !choice.worker })}></button>
      </div>
      <p class="about" id="{uid}-worker-about">On another computer{#if hw.worker.address}, at <span class="mono">{hw.worker.address}</span>{/if}. It gets the footage its models need. Rushes does not reserve it.
        {#if hw.worker.state === 'missing' && hw.worker.why}<span class="warn"><Icon name="warn" size={12} />{hw.worker.address ? `It did not answer: ${hw.worker.why}` : hw.worker.why}</span>{/if}
      </p>
    </li>
  {/if}
  {#if !setup}
  <li class="device" data-device="cpu">
    <div class="row"><span class="name">{hw.cpu.name || 'CPU'}</span><span class="dim num">{hw.cpu.cores} cores</span><span class="live">{hw.cpu.does_text}</span><span class="noswitch"></span></div>
  </li>
  {/if}
  {#each others as g (g.id)}
    <li class="device" data-device={g.id}>
      <div class="row"><span class="name">{g.name}</span>{#if g.builtin && g.name !== g.kind}<span class="dim">{g.kind}</span>{/if}{#if g.memory_gb}<span class="dim num">{g.memory_gb} GB</span>{/if}<span class="live">{g.does_text}</span><span class="noswitch"></span></div>
      {#if g.why}<p class="about">{g.why}</p>{/if}
    </li>
  {/each}
</ul>
{#if canReserve || (!hw.worker && !pairs)}
  <details class="more" open={startOpen}>
    <summary>More options</summary>
    {#if canReserve}
      <div class="row">
        <span class="opt" id="{uid}-keep">Keep the GPU reserved while the studio is open</span>
        <button class="switch" role="switch" aria-checked={choice.reserve === 'studio'} aria-labelledby="{uid}-keep" aria-describedby="{uid}-keep-about" onclick={() => set({ reserve: choice.reserve === 'studio' ? 'run' : 'studio' })}></button>
      </div>
      <p class="about" id="{uid}-keep-about">Other Rushes runs stay off the GPU until the studio closes, not only during a run. Other programs can still use it.</p>
    {/if}
    {#if !hw.worker && !pairs}
      <p class="about add"><strong>Use a GPU in another computer.</strong> Start Rushes there as the guide says, set its address here in <span class="mono">RUSHES_REMOTE_URL</span>, then start the studio again. <a href={WORKERS_DOCS_URL} target="_blank" rel="noopener noreferrer">How to add a device</a></p>
    {/if}
  </details>
{/if}

<style>
  .devices { list-style: none; margin: 0; padding: 0; }
  .device + .device { border-top: 1px solid var(--c-line); }
  .row { display: flex; align-items: center; flex-wrap: wrap; column-gap: var(--s-4); min-height: 40px; }
  .name { min-width: 0; font-weight: 550; overflow-wrap: anywhere; }
  .dim { flex: none; color: var(--c-muted); }
  .live { flex: none; margin-left: auto; color: var(--c-muted); font-size: var(--fs-sm); }
  .live.warn { color: var(--c-warning); }
  .noswitch { flex: none; width: 28px; }
  .about { margin: calc(-1 * var(--s-2)) calc(28px + var(--s-4)) var(--s-4) 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  .warn { display: flex; align-items: start; gap: var(--s-2); color: var(--c-warning); }
  .warn :global(svg) { flex: none; margin-top: 2px; }
  .more { margin-top: var(--s-4); padding-top: var(--s-2); border-top: 1px solid var(--c-line); }
  .more summary { display: inline-flex; align-items: center; min-height: var(--h-sm); color: var(--c-muted); font-size: var(--fs-sm); list-style: none; }
  .more summary::-webkit-details-marker { display: none; }
  .more summary::after { content: '▾'; margin-left: var(--s-2); }
  .more[open] summary::after { content: '▴'; }
  .more summary:hover { color: var(--c-text); }
  .opt { margin-right: auto; }
  .add { margin-top: var(--s-2); margin-right: 0; }
  .add strong { color: var(--c-text); font-weight: 550; }
  .add a { color: var(--c-text); }
  /* a narrow screen: the whole name first, then what it has and its state */
  @media (max-width: 600px) { .row > .name { flex-basis: 100%; padding-top: var(--s-4); } .noswitch { display: none; } }
  @media (pointer: coarse) {
    .row { min-height: var(--h-touch); }
    .more summary { min-height: var(--h-touch); }
    .noswitch { width: 44px; }
    .about { margin-right: 0; }
  }
</style>
