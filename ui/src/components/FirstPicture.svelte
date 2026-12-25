<script lang="ts">
  // Lies over a player that has not been played: the first frame that can be seen, where the video starts black.
  import { firstPicture } from '../lib/firstPicture';

  let { src, from = 0, shown }: { src: string; from?: number; shown: boolean } = $props();
  let picture = $state<string | null>(null);
  $effect(() => {
    let current = true;
    picture = null;
    void firstPicture(src, from, () => !current).then((p) => { if (current) picture = p; });
    return () => { current = false; };
  });
</script>

{#if picture && shown}<img src={picture} alt="" data-testid="first-picture" />{/if}

<style>
  img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; pointer-events: none; }
</style>
