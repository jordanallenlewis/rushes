<script module lang="ts">
  import { SvelteSet } from 'svelte/reactivity';

  /** One choice for the whole group, even for examples that scroll into view later. */
  export class Playback {
    requested = $state<boolean>();
    running = new SvelteSet<string>();
  }
</script>

<script lang="ts">
  import Icon from './Icon.svelte';

  let { playback }: { playback: Playback } = $props();
  const playing = $derived(playback.running.size > 0);
</script>

<button class="btn ghost sm" onclick={() => playback.requested = !playing}>
  <Icon name={playing ? 'pause' : 'play'} size={14} />{playing ? 'Pause examples' : 'Play examples'}
</button>
