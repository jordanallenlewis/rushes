<script lang="ts">
  import type { Failure } from '../lib/runState';
  import Icon from './Icon.svelte';
  let { failure }: { failure: Failure } = $props();
</script>

<section class="panel final" aria-label="Final check">
  <h2>Final check</h2>
  <ul>
    {#each failure.gates as gate (gate.name)}
      <li class={gate.kind}><Icon name={gate.kind === 'failed' ? 'octagon' : 'warn'} /><span><b>{gate.kind === 'failed' ? 'failed' : 'warning'}</b> {gate.plain}</span><code class="mono">{gate.name}</code></li>
    {/each}
  </ul>
  {#if failure.passed}<details><summary><Icon name="check" />{failure.passed} others passed</summary></details>{/if}
</section>

<style>
  .final { padding: var(--s-16); }
  h2 { font-size: var(--fs-lg); line-height: var(--lh-lg); }
  ul { list-style: none; margin: var(--s-8) 0 0; padding: 0; }
  li { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: var(--s-8); min-height: 40px; }
  li.failed { color: var(--c-danger); }
  li.warn { color: var(--c-warning); }
  li span { color: var(--c-text); }
  li b { color: inherit; margin-right: var(--s-4); }
  code { color: var(--c-faint); font-size: var(--fs-xs); }
  details { margin-top: var(--s-8); color: var(--c-success); }
  summary { display: flex; align-items: center; gap: var(--s-8); cursor: pointer; }
</style>
