<script lang="ts">
  import { app } from '../../lib/app.svelte';
  import { bytes } from '../../lib/noticeModel';
  import { playInView } from '../../lib/playInView';
  import type { Plugin } from '../../lib/types';
  import Icon from '../Icon.svelte';

  let { plugins, onchange }: { plugins: Plugin[]; onchange: () => void } = $props();
  let playing = $state<Record<string, boolean>>({});
  let requested = $state<Record<string, boolean | undefined>>({});
  let failed = $state<Record<string, boolean>>({});
</script>

<!-- The reviewed clips use the same landscape for before/after comparisons in Settings.
     In setup, key out the purple sky and hills to show the actual lettering and lit rings
     on their own. Keep the timed words in the full HyperFrames scene. -->
<svg width="0" height="0" aria-hidden="true">
  <filter id="setup-lettering" color-interpolation-filters="sRGB">
    <feColorMatrix values="1 0 0 0 0
                           0 1 0 0 0
                           0 0 1 0 0
                           0 3 0 0 -1.6" />
  </filter>
  <filter id="setup-rings" color-interpolation-filters="sRGB">
    <feColorMatrix values="1 0 0 0 0
                           0 1 0 0 0
                           0 0 1 0 0
                          -14 34 -12.5 0 -0.35" />
  </filter>
</svg>

<div class="examples">
  {#each plugins as p (p.id)}
    <article data-plugin={p.id}>
      {#if p.sample}
        <div class="picture">
          <div class="clip">
            {#if failed[p.id]}
              <img src={app.client.pluginSample(p.id, 'webp')} alt={p.description} />
            {:else}
              <video muted loop playsinline preload="none" use:playInView={requested[p.id]}
                src={app.client.pluginSample(p.id, 'webm')} poster={app.client.pluginSample(p.id, 'webp')}
                aria-label={p.description} onplaying={() => playing[p.id] = true} onpause={() => playing[p.id] = false}
                onerror={() => failed[p.id] = true}></video>
            {/if}
          </div>
          {#if !failed[p.id]}
            <button class="toggle" aria-label="{playing[p.id] ? 'Pause' : 'Play'} the {p.name} example"
              onclick={() => requested[p.id] = !playing[p.id]}>
              <Icon name={playing[p.id] ? 'pause' : 'play'} size={15} />
            </button>
          {/if}
        </div>
      {/if}
      <button class="options" onclick={onchange}>
        <span class="sr-only">See options for</span>
        <span class="label-row">
          <strong>{p.name}</strong>
          <span class="size">{p.ready ? 'Installed' : p.installable ? bytes(p.download_bytes) : 'Unavailable'}</span>
          <Icon name="chevron-right" size={15} />
        </span>
        <span>{p.description}</span>
        {#if p.sample && p.sample_version && p.sample_version !== p.version}
          <span class="version">Example made with {p.name} {p.sample_version}.</span>
        {/if}
      </button>
    </article>
  {:else}
    <p role="status">Choose Change to check which plugins are available.</p>
  {/each}
</div>

<style>
  svg { position: absolute; }
  .examples { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s-6); }
  .examples > p { grid-column: 1 / -1; }
  article { overflow: hidden; border-radius: var(--r-lg); border: 1px solid var(--c-line); background: var(--c-surface); }
  .picture { position: relative; aspect-ratio: 16 / 9; overflow: hidden; }
  .clip, img, video { display: block; width: 100%; height: 100%; outline: none; }
  [data-plugin="graphics/cinetic"] .picture {
    background: linear-gradient(125deg, color-mix(in oklch, var(--c-here) 32%, var(--c-surface)), var(--c-bg));
  }
  [data-plugin="graphics/cinetic"] :is(img, video) {
    filter: url('#setup-lettering');
    clip-path: inset(31% 0 23%);
  }
  [data-plugin="graphics/bloodshot"] .picture {
    background: radial-gradient(ellipse at 45% 30%, var(--c-text), color-mix(in oklch, var(--c-you) 28%, var(--c-line-strong)));
  }
  [data-plugin="graphics/bloodshot"] .clip { filter: drop-shadow(0 8px 10px var(--c-smoke)); }
  [data-plugin="graphics/bloodshot"] :is(img, video) {
    filter: url('#setup-rings');
    clip-path: polygon(10% 0, 70% 0, 70% 30%, 85% 47%, 85% 100%, 10% 100%);
  }
  .toggle {
    position: absolute; bottom: var(--s-4); left: var(--s-4); display: grid; place-items: center;
    width: var(--h-md); height: var(--h-md); color: var(--c-on-media); background: var(--c-media-scrim); border: 0; border-radius: 50%;
  }
  .toggle:hover { background: var(--c-bg); }
  .options {
    display: grid; width: 100%; gap: var(--s-3); padding: var(--s-6); border: 0;
    background: transparent; color: var(--c-muted); text-align: left; line-height: 1.45;
  }
  .options:hover { background: var(--c-hover); }
  .options:focus-visible { outline-offset: -2px; }
  .label-row { display: flex; align-items: center; gap: var(--s-2); }
  strong { margin-right: auto; color: var(--c-text); font-size: var(--fs-xl); }
  .size, .version { font-size: var(--fs-md); }
  @media (max-width: 760px) {
    .examples { grid-template-columns: minmax(0, 1fr); max-width: 460px; margin-inline: auto; }
    .toggle { height: var(--h-touch); width: var(--h-touch); }
  }
</style>
