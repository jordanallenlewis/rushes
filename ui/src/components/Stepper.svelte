<script lang="ts">
  import type { RunView } from '../lib/runModel';
  import { stageStatus } from '../lib/runState';
  import { stepName } from '../lib/stepNames';
  import Icon from './Icon.svelte';

  let { run, selected = null, onselect }: { run: RunView; selected?: string | null; onselect: (stage: string) => void } = $props();
</script>

<nav class="stepper panel" aria-label="Pipeline stages">
  <ol>
    {#each run.order as name, i (name)}
      {@const st = run.stages[name]}
      {@const status = stageStatus(st)}
      {@const prev = i > 0 ? run.stages[run.order[i - 1]] : null}
      <li class="node {status}" class:sel={selected === name}>
        {#if i > 0}<span class="link" class:filled={prev?.status === 'done'}></span>{/if}
        <button onclick={() => onselect(name)} aria-current={status === 'running' ? 'step' : undefined} aria-label="{stepName(name)}: {status}">
          <span class="dot">
            {#if status === 'done'}<Icon name="check" size={12} />{:else if status === 'failed'}<Icon name="x" size={12} />{/if}
          </span>
          <span class="nm">{stepName(name)}</span>
        </button>
      </li>
    {/each}
  </ol>
</nav>

<style>
  .stepper { padding: 14px 16px 10px; overflow-x: auto; }
  ol { display: flex; list-style: none; margin: 0; padding: 0; min-width: max-content; }
  .node { position: relative; flex: 1; min-width: 64px; display: flex; justify-content: center; }
  .link { position: absolute; top: 10px; right: calc(50% + 14px); left: calc(-50% + 14px); height: 2px; border-radius: var(--r-xs); background: var(--c-line); }
  .link.filled { background: var(--c-success); }
  button { display: flex; flex-direction: column; align-items: center; gap: 7px; background: none; border: none; padding: 0 2px 4px; border-radius: var(--r-sm); min-height: 44px; }
  .dot { width: 22px; height: 22px; border-radius: 50%; display: grid; place-items: center; box-shadow: inset 0 0 0 2px var(--c-faint); color: var(--c-bg); transition-property: background-color, box-shadow; transition-duration: var(--m-base); transition-timing-function: var(--ease); }
  .done .dot { background: var(--c-success); box-shadow: none; }
  .failed .dot { background: var(--c-danger); box-shadow: none; }
  .running .dot { box-shadow: inset 0 0 0 2px var(--c-text), 0 0 0 5px var(--c-hover); }
  .running .dot::after { content: ''; width: 8px; height: 8px; border-radius: 50%; background: var(--c-text); animation: pulse 1.4s ease-in-out infinite; }
  .nm { font-size: var(--fs-sm); color: var(--c-muted); white-space: nowrap; }
  .waiting .nm { color: var(--c-faint); }
  .running .nm { color: var(--c-text); font-weight: 600; }
  .sel .nm { color: var(--c-accent); }
  button:hover .nm { color: var(--c-text); }
  @media (pointer: coarse) {
    .node { min-width: 84px; }
  }
</style>
