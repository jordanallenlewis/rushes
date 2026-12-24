<script lang="ts">
  // The way to the part of the account page that says why somebody may not write, or lets them choose their handle.
  import { hub } from '../../lib/hub.svelte';
  import Icon from '../Icon.svelte';
</script>

{#if hub.reasonPage}<a class="btn" href={hub.reasonPage} target="_blank" rel="noopener noreferrer">Open account<Icon name="external" size={14} /></a>{/if}

<style>
  a { justify-self: start; flex: none; }
</style>
