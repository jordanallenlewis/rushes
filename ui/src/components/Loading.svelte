<script lang="ts">
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';

  let { onretry, connecting = false }: { onretry: () => void; connecting?: boolean } = $props();
  let show = $state(false);
  let message = $state('');
  onMount(() => {
    const delay = setTimeout(() => (show = true), 300);
    const slow = setTimeout(() => (message = connecting ? 'Connecting to Rushes…' : 'Still loading…'), connecting ? 3000 : 5000);
    const late = setTimeout(() => (message = 'Rushes does not answer.'), 15000);
    return () => { clearTimeout(delay); clearTimeout(slow); clearTimeout(late); };
  });
</script>

<div class="loading" aria-busy="true">
  {#if message && !app.offline}
    <p role="status">{message} {#if message.endsWith('.')}<button class="btn" onclick={onretry}>Try again</button>{/if}</p>
  {/if}
  {#if connecting || show}
  <div class="rows">{#each [1, 2, 3, 4, 5, 6] as i (i)}<div></div>{/each}</div>
  <div class="picture"></div>
  <div class="wave"></div>
  {/if}
</div>

<style>
  .loading { flex: 1; display: grid; grid-template-columns: 30% 1fr; grid-template-rows: auto 1fr auto; gap: var(--s-6); padding: var(--s-6); min-height: 0; overflow: hidden; color: var(--c-muted); }
  .loading p, .wave { grid-column: 1 / -1; }
  .rows, .picture { grid-row: 2; }
  .rows div, .picture, .wave { border-radius: var(--r-sm); background: var(--c-raised); }
  .rows div { height: var(--h-md); margin-bottom: var(--s-4); }
  .wave { height: var(--h-touch); }
  @media (max-width: 600px) {
    .loading { grid-template-columns: 1fr; }
    .picture { aspect-ratio: 16 / 9; }
    .rows { grid-row: 3; }
  }
</style>
