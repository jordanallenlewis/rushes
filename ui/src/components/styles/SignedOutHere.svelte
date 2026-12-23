<script lang="ts">
  // Signed out on this computer, but the site could not be told: what that means, and where to end it there.
  import { hub } from '../../lib/hub.svelte';
  import Icon from '../Icon.svelte';
  const address = $derived(hub.state?.address ?? '');
</script>

{#if hub.untold && !hub.handle}
  <div class="note" role="status" data-testid="untold">
    <p><b>You are signed out on this computer.</b> The site could not be told. To end the sign-in there too, open your page and remove Rushes.</p>
    <div class="acts">{#if address.startsWith('https://') || address.startsWith('http://127.0.0.1')}<a class="btn" href="{address}/hub" target="_blank" rel="noopener noreferrer">Open your page<Icon name="external" size={14} /></a>{/if}<button class="btn ghost" onclick={() => (hub.untold = false)}>Close</button></div>
  </div>
{/if}

<style>
  .note { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--s-4) var(--s-6); padding: var(--s-5) var(--s-6); border-radius: var(--r-md); background: var(--c-raised); }
  p { flex: 1 1 320px; color: var(--c-muted); text-wrap: pretty; } b { color: var(--c-text); }
  .acts { display: flex; gap: var(--s-4); }
</style>
