<script lang="ts">
  // The sample of a style. A picture first; the clip is asked for only when somebody points at it, reaches it by
  // keyboard or presses play, and only one plays at a time. With less motion nothing starts by itself.
  import { app } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import { reducedMotion } from '../../lib/motion';
  import { styleName } from '../../lib/styleWords';
  import type { StyleCard, StyleFacts } from '../../lib/types';
  import Icon from '../Icon.svelte';
  import StyleDrawing from './StyleDrawing.svelte';

  /** `drawn`: what it is drawn from without a sample, where more is known than the card says. */
  let { style, wanted = false, big = false, drawn }: { style: StyleCard; wanted?: boolean; big?: boolean; drawn?: StyleFacts } = $props();
  let bad = $state(false); let shown = $state(false); let failed = $state(false); let running = $state(false);
  const id = $derived(`${big ? 'page' : 'card'}:${style.id}`);
  const on = $derived(hub.playing === id);
  const clip = $derived(style.clip && !failed);

  $effect(() => {
    if (!wanted || !clip || reducedMotion()) return;
    const mine = id;
    const t = setTimeout(() => (hub.playing = mine), 120);
    return () => { clearTimeout(t); if (hub.playing === mine) hub.playing = ''; };
  });
  $effect(() => { const mine = id; return () => { if (hub.playing === mine) hub.playing = ''; }; });
  $effect(() => { if (!on) running = false; });
</script>

<div class="media" class:big>
  {#if style.poster && !bad}<img src={app.client.styleMedia(style.id, 'poster.jpg', style.version)} alt="" class:shown loading="lazy" decoding="async" onload={() => (shown = true)} onerror={() => (bad = true)} />
  {:else}<StyleDrawing facts={drawn ?? style.drawn ?? style.facts} kind={style.kind} />{/if}
  {#if on && clip}
    <video class:running src={app.client.styleMedia(style.id, 'clip.mp4', style.version)} muted loop autoplay playsinline tabindex="-1" aria-hidden="true" onplaying={() => (running = true)} onerror={() => { failed = true; hub.playing = ''; }}></video>
  {/if}
  {#if clip}
    <button class="play" class:on aria-label="{on ? 'Stop' : 'Play'} the sample of {styleName(style.name)}" onclick={() => (hub.playing = on ? '' : id)}><Icon name={on ? 'stop' : 'play'} size={big ? 20 : 16} /></button>
  {/if}
</div>

<style>
  .media { position: relative; aspect-ratio: 16 / 9; overflow: hidden; border-radius: var(--r-md); background: var(--c-raised); }
  img, video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; outline-color: transparent; }
  img { opacity: 0; transition: opacity var(--m-base) var(--ease); } img.shown { opacity: 1; }
  .media::after { content: ''; position: absolute; inset: 0; border-radius: inherit; box-shadow: inset 0 0 0 1px var(--c-line); pointer-events: none; }
  video { background: var(--c-media-bg); opacity: 0; transition: opacity var(--m-base) var(--ease); }
  video.running { opacity: 1; }
  .play { position: absolute; z-index: 2; right: var(--s-4); bottom: var(--s-4); display: none; place-items: center; width: var(--h-md); height: var(--h-md); padding: 0; border: 0; border-radius: 50%; background: var(--c-media-scrim); color: var(--c-on-media); transition: transform var(--m-fast) var(--ease); }
  .play:active { transform: scale(0.96); }
  .big .play { display: grid; width: var(--h-touch); height: var(--h-touch); }
  @media (pointer: coarse), (prefers-reduced-motion: reduce) { .play { display: grid; width: var(--h-touch); height: var(--h-touch); } }
  :global(:root[data-motion='reduce']) .play { display: grid; }
</style>
