<script lang="ts">
  // What people gave: one star, the number and how many. Below three ratings there is no average.
  import Icon from '../Icon.svelte';
  let { rating, long = false }: { rating: { count: number; average: number | null }; long?: boolean } = $props();
  const people = $derived(`${rating.count} rating${rating.count === 1 ? '' : 's'}`);
</script>

{#if rating.average !== null}
  <span class="stars num"><Icon name="star" size={12} /><span class="sr-only">Rated </span>{rating.average.toFixed(1)}<span class="sr-only"> of 5</span>{#if long}<span class="n">from {people}</span>{:else}<span class="n" aria-hidden="true">({rating.count})</span>{/if}</span>
{:else}<span class="stars n num">{rating.count ? people : 'Not rated yet'}</span>{/if}

<style>
  .stars { display: inline-flex; align-items: center; gap: var(--s-2); white-space: nowrap; }
  .stars :global(svg) { fill: currentColor; }
  .n { color: var(--c-muted); }
</style>
