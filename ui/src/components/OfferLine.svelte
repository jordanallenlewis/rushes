<script lang="ts">
  // One quiet line at the end of a block on the page of a finished video: what would make the next one better, and the
  // button that gets it. It is the notice in the bell's list (OFFER), in one sentence: "Not now" there takes it away
  // here. Without an offer it takes no space.
  import { tick } from 'svelte';
  import { offers } from '../lib/noticeModel';
  import { notices } from '../lib/notices.svelte';
  import { OFFER } from '../lib/noticeSources.svelte';

  const n = $derived.by(() => { const x = notices.find(OFFER); return x?.line && !x.answered && (offers(x) || x.weight === 'progress' || x.tone === 'error') ? x : null; });
  let root = $state<HTMLElement>();
  async function get() {
    if (!n) return;
    notices.answer(n.id);
    await tick();
    root?.focus(); // the button is gone
  }
</script>

{#if n}
  <div class="offer-line" bind:this={root} role="group" aria-label="A download that would help" tabindex="-1">
    {#if n.weight === 'progress'}
      <p class="num">Downloading{n.progress?.text ? `, ${n.progress.text}` : ''}</p>
    {:else}
      <p>{n.line}</p>
      {#if n.main}<button class="btn sm" onclick={() => void get()}>{n.main.label}</button>{/if}
    {/if}
  </div>
{/if}

<style>
  .offer-line { flex: none; display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-2) var(--s-4); min-height: var(--h-touch); padding: var(--s-2) var(--s-4) var(--s-2) var(--s-6); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); outline: none; }
  p { flex: 1 1 auto; }
  .num { font-variant-numeric: tabular-nums; }
  @media (pointer: coarse) { .btn { min-height: var(--h-touch); } }
</style>
