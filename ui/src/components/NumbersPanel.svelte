<script lang="ts">
  // The picture of numbers on one part (#1098): what it shows, or the way to one.
  import NumbersDialog from './NumbersDialog.svelte';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { kindName } from '../lib/numbers';

  let { b, id }: { b: BoardSession; id: string } = $props();
  const known = $derived(b.answer?.numbers);
  // what was taken away here is gone at once, before the server has answered
  const shown = $derived((known?.parts[id] ?? []).filter((r) => Object.hasOwn(b.entries, r.entry)));
  const speaks = $derived(!!b.answer?.words[id]?.words.length);
  let open = $state(false);
</script>

{#if known && (speaks || shown.length)}
  <div><dt>Numbers</dt>
    <dd>
      {#each shown as r (r.entry)}
        <p>{r.data.title}</p>
        <p class="muted">{kindName(r.data.kind)} from {r.data.file}</p>
        {#if r.problem}<p class="problem" role="status">Not shown: {r.problem}</p>{/if}
        <div class="row">
          <button class="btn sm" onclick={() => (open = true)}>Change</button>
          <button class="btn sm" onclick={() => b.edit('Took the numbers away', { [r.entry]: undefined })}>Take away</button>
        </div>
      {:else}
        <div class="row"><button class="btn sm" onclick={() => (open = true)}>Show numbers here</button></div>
      {/each}
    </dd></div>
{/if}
{#if open}<NumbersDialog {b} {id} now={shown[0] ?? null} onclose={() => (open = false)} />{/if}

<style>
  dt { margin-bottom: var(--s-1); color: var(--c-faint); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  dd { display: flex; flex-direction: column; gap: var(--s-2); margin: 0; font-size: var(--fs-lg); line-height: var(--lh-xl); font-weight: var(--fw-md); }
  .muted, .problem { font-size: var(--fs-md); font-weight: 400; }
  .problem { color: var(--c-warning); }
  .row { display: flex; gap: var(--s-2); }
</style>
