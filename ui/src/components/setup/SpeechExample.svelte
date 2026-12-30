<script lang="ts">
  import { onMount } from 'svelte';
  import { words } from '../../../../examples/example-interview/setup.json';
  import Icon from '../Icon.svelte';

  const clip = new URL('../../../../examples/example-interview/setup.mp4', import.meta.url).href;
  let paused = $state(true);
  let time = $state(0.8);
  let peaks = $state.raw<number[]>([]);
  // Read the actual speech once, locally. The example is still playable without Web Audio.
  onMount(() => {
    const cancel = new AbortController();
    async function measure() {
      const bytes = await (await fetch(clip, { signal: cancel.signal })).arrayBuffer();
      const decoder = new OfflineAudioContext(1, 1, 16000);
      const samples = (await decoder.decodeAudioData(bytes)).getChannelData(0);
      const bars = 120, size = Math.floor(samples.length / bars);
      peaks = Array.from({ length: bars }, (_, i) => {
        const part = samples.subarray(i * size, (i + 1) * size);
        return Math.min(1, Math.sqrt(part.reduce((sum, v) => sum + v * v, 0) / size) * 4);
      });
    }
    void measure().catch(() => {});
    return () => cancel.abort();
  });
  const lines = [words.slice(0, 7), words.slice(8, 14), words.slice(15).filter(w => w.w !== 'uh')];
</script>

<div class="sample">
  <audio src={clip} bind:paused bind:currentTime={time} onended={() => time = 0}></audio>
  <button class="btn" aria-label={paused ? 'Listen to the interview' : 'Pause the interview'} onclick={() => paused = !paused}>
    <Icon name={paused ? 'play' : 'pause'} size={20} />
  </button>
  <div class="wave">
    <svg viewBox="0 0 480 64" aria-hidden="true" preserveAspectRatio="none">
      {#each peaks as peak, i}
        <path d="M{i*4+2} {32-peak*30}v{Math.max(1, peak*60)}" class:heard={i / peaks.length < time / 6.5} />
      {/each}
    </svg>
    <input type="range" min="0" max="6.5" step="0.01" aria-label="Move through the interview" bind:value={time} />
  </div>
</div>
<p lang="en">
  {#each lines[time < 2.37 ? 0 : time < 4.29 ? 1 : 2] as word}
    <span class:current={time >= word.t0 && time < word.t1}>{word.w}</span>{' '}
  {/each}
</p>

<style>
  .sample { display: flex; align-items: center; gap: var(--s-6); }
  button.btn { width: var(--h-touch); height: var(--h-touch); border-radius: 50%; padding: 0; }
  .wave { flex: 1; min-width: 0; position: relative; }
  svg { display: block; height: 68px; width: 100%; }
  path { stroke: var(--c-line-strong); stroke-width: 2.6; stroke-linecap: round; }
  path.heard { stroke: var(--c-text); }
  input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; cursor: pointer; }
  .wave:focus-within { outline: 2px solid var(--c-focus); }
  p { text-align: center; font-size: var(--fs-2xl); font-weight: 550; margin: var(--s-5) 0 var(--s-8); }
  .current { color: var(--c-here); }
  @media (max-width: 600px) { p { font-size: var(--fs-lg); } }
</style>
