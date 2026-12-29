<script lang="ts">
  // Public-domain stills and their credit are listed in docs/assets/thumbs-target/MANIFEST.md.
  import { captionFaces } from '../../lib/setupTaste.svelte';
  import { drawing } from '../../lib/styleDrawing';
  import type { StyleFacts } from '../../lib/types';

  let { name, facts }: { name: string; facts: StyleFacts } = $props();
  const interview = new URL('../../../../docs/assets/thumbs-target/nasa-2-degrees/subject.jpg', import.meta.url).href;
  const globe = new URL('../../../../docs/assets/thumbs-target/nasa-ice-age/plate.jpg', import.meta.url).href;
  const map = new URL('../../../../docs/assets/thumbs-target/nasa-2-degrees/plate.jpg', import.meta.url).href;
  const screen = $derived(/screen|tutorial|game|product/.test(name));
  const narrated = $derived(/essay|voice|news|travel|vlog|narrated/.test(name));
  const image = $derived(screen ? map : narrated ? globe : interview);
  const soft = $derived(image === interview && facts['bokeh.enabled'] === true);
  const fit = $derived(facts['picture.fit']);
  const pad = $derived(image !== interview && (fit === 'pad' || fit === 'blur'));
  const sample = $derived(drawing(facts));
  const caption = $derived(sample.captions);
  const tall = $derived(sample.box.h > sample.box.w);
  const family = $derived(caption && caption.font !== 'Inter' && captionFaces.includes(caption.font)
    ? '"' + caption.font + '", "Inter Variable", sans-serif' : '"Inter Variable", sans-serif');
</script>

<span class="frame" aria-hidden="true" dir="ltr" class:tall>
  {#if soft || (pad && fit === 'blur')}
    <img class="behind" class:speaker={image === interview} src={image} alt="" style:scale={sample.close} />
  {/if}
  <img class:speaker={image === interview} class:cutout={soft} class:pad src={image} alt="" style:scale={pad ? 1 : sample.close} />
  {#if screen}
    <img src={interview} class="corner" class:circle={facts['camoverlay.style'] === 'circle'} class:cutout={facts['camoverlay.style'] === 'cutout'} class:left={facts['camoverlay.corner'] === 'left'} alt="" />
  {/if}
  {#if caption}
    <span class="line" class:shaded={facts['captions.scrim'] === 'always'} style:font-family={family} style:font-weight={caption.weight} style:color={caption.fill}
      style:font-size="{caption.size * 100 / sample.box.h}cqh" style:top="{Number(facts['captions.position'] ?? 0.879) * 100}%">
      <span>Over <span style:color={caption.lines.some((line) => line.words.some((w) => w.lit)) ? caption.accent : undefined}>two</span> degrees</span>
      {#if Number(facts['captions.lines'] ?? 1) === 2}<span>Fahrenheit</span>{/if}
    </span>
  {/if}
</span>

<style>
  @font-face { font-family: 'Abril Fatface'; src: url('../../../../src/rushes/data/fonts/AbrilFatface-Regular.ttf') format('truetype'); font-display: swap; }
  @font-face { font-family: Anton; src: url('../../../../src/rushes/data/fonts/Anton-Regular.ttf') format('truetype'); font-display: swap; }
  @font-face { font-family: 'Instrument Serif'; src: url('../../../../src/rushes/data/fonts/instrument-serif/InstrumentSerif-Regular.ttf') format('truetype'); font-display: swap; }
  .frame { display: block; position: relative; overflow: hidden; width: 100%; height: 100%; container-type: size; border-radius: inherit; background: black; }
  .frame.tall { width: auto; aspect-ratio: 9 / 16; margin: auto; }
  img { width: 100%; height: 100%; display: block; object-fit: cover; }
  img.behind { position: absolute; inset: 0; filter: blur(1.8cqh); }
  img.pad { position: relative; object-fit: contain; }
  img.cutout { position: relative; mask: url('../../../../docs/assets/thumbs-target/nasa-2-degrees/subject-alpha.png') center 2% / cover no-repeat luminance; }
  img.speaker { object-position: center 2%; transform-origin: center 20%; }
  img.corner { position: absolute; bottom: 19%; right: 5%; width: 20%; height: 34%; border-radius: var(--r-sm); object-position: top; }
  img.circle { border-radius: 50%; }
  img.left { left: 5%; right: auto; }
  .line { position: absolute; inset-inline: 0; transform: translateY(-82%); line-height: 1.12; text-align: center; white-space: nowrap; text-shadow: 0 0.05em 0.12em black; -webkit-text-stroke: 0.08em black; paint-order: stroke; }
  .line > span { display: block; }
  .line.shaded > span { width: fit-content; padding: 0.1em 0.35em; margin-inline: auto; background: var(--c-smoke); border-radius: var(--r-sm); }
</style>
