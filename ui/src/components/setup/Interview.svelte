<script lang="ts">
  import { playInView } from '../../lib/playInView';
  import { drawing } from '../../lib/styleDrawing';
  import type { StyleFacts } from '../../lib/types';
  import { words } from '../../../../examples/example-interview/setup.json';
  import Icon from '../Icon.svelte';

  const clip = new URL('../../../../examples/example-interview/setup.mp4', import.meta.url).href;
  const map = new URL('../../../../docs/assets/thumbs-target/nasa-2-degrees/plate.jpg', import.meta.url).href;

  let { name, facts, controls = false, playing = $bindable(), running = $bindable(false) }: {
    name: string; facts: StyleFacts; controls?: boolean; playing?: boolean; running?: boolean;
  } = $props();
  const screen = $derived(/screen|tutorial/.test(name));
  const tall = $derived(facts['render.width'] && facts['render.height'] ? Number(facts['render.width']) < Number(facts['render.height']) : name === 'short-vertical');
  const caption = $derived(drawing(facts).captions);
  const spoken = words.filter(w => w.w !== 'uh');
  let time = $state(0.8);
  const now = $derived(spoken.filter(w => time >= w.t0).length - 1);
  const lines = $derived(tall ? [0, 4, 7, 11, 13] : [0, 4, 7, 13]);
  const line = $derived(Math.max(0, lines.filter(start => start <= now).length - 1));
  const phrase = $derived(facts['captions.show'] === 'word' ? spoken.slice(Math.max(0, now), Math.max(0, now) + 1)
    : spoken.slice(lines[line], lines[line + 1]));
</script>

<span class="preview" class:tall class:screen dir="ltr">
  {#if screen}<img src={map} alt="" />{/if}
  <video src={clip + '#t=0.8'} muted playsinline loop preload="auto" aria-hidden="true" use:playInView={playing}
    onplaying={() => running = true} onpause={() => running = false}
    ontimeupdate={e => time = e.currentTarget.currentTime}
    class:left={facts['camoverlay.corner'] === 'left'} class:circle={facts['camoverlay.style'] === 'circle'}></video>
  {#if caption}
    <span aria-hidden="true" class="caption" style:color={caption.fill} style:font-weight={caption.weight}
      style:top="{100 * Number(facts['captions.position'] ?? (tall ? 0.708 : 0.879))}%"
      style:font-family={'"' + caption.font + '", "Inter Variable", sans-serif'}
      style:font-size="max(var(--fs-micro), {100 * Number(facts['captions.size'] || (tall ? 0.056 : 0.078))}cqh)">
      {#each phrase as word}<span style:color={word === spoken[now] && facts['captions.highlight'] !== 'none' ? caption.accent : undefined}>{word.w}</span>{' '}{/each}
    </span>
  {/if}
  {#if controls}
    <button class="btn" aria-label={running ? 'Pause preview' : 'Play preview'} onclick={() => playing = !running}>
      <Icon name={running ? 'pause' : 'play'} />
    </button>
  {/if}
</span>

<style>
  .preview { position: relative; display: block; width: 100%; height: 100%; container-type: size; overflow: hidden; border-radius: inherit; background: var(--c-bg); }
  .preview.tall { width: auto; aspect-ratio: 9/16; margin-inline: auto; }
  .tall .caption { line-height: 1.05; }
  video, img { display: block; width: 100%; height: 100%; object-fit: cover; object-position: 54% 25%; }
  .screen video { position: absolute; bottom: 21%; right: 4%; width: 30%; height: 35%; border-radius: var(--r-md); box-shadow: var(--e-pop); }
  .screen video.left { left: 4%; right: auto; }
  .screen video.circle { border-radius: 50%; width: auto; aspect-ratio: 1; }
  .caption { position: absolute; inset-inline: 3%; transform: translateY(-85%); text-align: center; text-shadow: 0 1px 3px var(--c-media-scrim); -webkit-text-stroke: 0.09em var(--c-media-scrim); paint-order: stroke; line-height: 1.15; text-wrap: balance; }
  .caption span { paint-order: stroke; }
  button.btn { position: absolute; left: var(--s-5); top: var(--s-5); width: var(--h-md); height: var(--h-md); padding: 0; border-radius: 50%; background: var(--c-media-scrim); color: var(--c-on-media); }
</style>
