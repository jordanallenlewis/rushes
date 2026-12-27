<script lang="ts">
  // Keep a style for later. Private: the list is on this computer and nobody is told.
  import { hub } from '../../lib/hub.svelte';
  import { styleName } from '../../lib/styleWords';
  import type { StyleCard } from '../../lib/types';
  import Icon from '../Icon.svelte';
  let { style, small = false }: { style: StyleCard; small?: boolean } = $props();
  const on = $derived(hub.isSaved(style.id));
</script>

{#if hub.elsewhere}<!-- the list belongs to the person at that computer -->{:else if small}
  <button class="mark" class:on aria-pressed={on} aria-label="Save {styleName(style.name)}" title={on ? 'Saved. Click to take it out' : 'Save for later'} onclick={() => void hub.save(style, !on)}><Icon name="bookmark" size={16} /></button>
{:else}
  <button class="btn lg save" class:on aria-pressed={on} title={on ? 'Click to take it out of your saved styles' : 'Keeps it in a list on this computer. Nobody else sees it'} onclick={() => void hub.save(style, !on)}><Icon name="bookmark" size={14} />{on ? 'Saved' : 'Save'}</button>
{/if}

<style>
  .mark { position: absolute; z-index: 2; top: var(--s-4); right: var(--s-4); display: grid; place-items: center; width: var(--h-md); height: var(--h-md); padding: 0; border: 0; border-radius: 50%; background: var(--c-media-scrim); color: var(--c-on-media); opacity: 0; transition: opacity var(--m-fast) linear, transform var(--m-fast) var(--ease); }
  .mark:active { transform: scale(0.96); }
  .mark.on, .mark:focus-visible, :global(.tile:hover) .mark { opacity: 1; }
  .on :global(svg) { fill: currentColor; }
  @media (pointer: coarse) { .mark { width: var(--h-touch); height: var(--h-touch); opacity: 1; } }
</style>
