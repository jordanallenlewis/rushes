<script lang="ts">
  // The first Tab stop of every page: past the sidebar and the toolbar, into the page itself. It also keeps the focus
  // from falling off the page (focusKeep.ts).
  import { onMount } from 'svelte';
  import { focusHome, keepFocus } from '../lib/focusKeep';

  onMount(() => keepFocus());
</script>

<!-- the address of a page is after the #, so the link moves the focus itself -->
<a class="skip" href="#content" onclick={(e) => { e.preventDefault(); focusHome(); }}>Skip to content</a>

<style>
  .skip { position: fixed; z-index: 70; top: var(--s-3); left: var(--s-3); display: inline-flex; align-items: center; min-height: var(--h-md); padding: 0 var(--s-5); border-radius: var(--r-sm); background: var(--c-raised); box-shadow: var(--e-pop); color: var(--c-text); text-decoration: none; }
  .skip:not(:focus) { clip-path: inset(50%); pointer-events: none; }
  @media (pointer: coarse) { .skip { min-height: var(--h-touch); } }
</style>
