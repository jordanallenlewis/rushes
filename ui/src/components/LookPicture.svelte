<script lang="ts">
  import type { Comparison } from '../lib/lookFrame';

  let { picture, small = false }: { picture: Comparison; small?: boolean } = $props();
  const uid = $props.id();
  const frame = $derived(picture.frame);
  const size = $derived(960 * Number(frame.settings['camoverlay.size'] || 0.3));
  const corner = $derived(String(frame.settings['camoverlay.corner']));
  const width = $derived(picture.camera === 'circle' ? size * 0.7 : size);
  const height = $derived(picture.camera === 'circle' ? width : size * 9 / 16);
  const gap = $derived(picture.camera === 'cutout' ? 0 : 960 * Number(frame.settings['camoverlay.margin'] ?? 0.025));
  const x = $derived(corner.endsWith('left') ? gap : 960 - width - gap);
  const y = $derived(corner.startsWith('top') ? gap : 540 - height - gap);
  const text = $derived(picture.words.join(' '));
  const font = $derived(Math.min(small ? 73 : picture.caption === 'bold' ? 47 : 38, 1440 / Math.max(1, text.length)));
  const accent = $derived(String(frame.settings['brand_values.accent_color'] || '#ffd056'));
</script>

<svg viewBox="0 0 960 540" aria-hidden="true" data-camera={picture.camera} data-caption={picture.caption}>
  <defs>
    <clipPath id="{uid}-crop"><rect {x} {y} {width} {height} rx={picture.camera === 'circle' ? width / 2 : height * 0.08} /></clipPath>
    {#if frame.mask}
      <mask id="{uid}-subject" maskUnits="userSpaceOnUse" x="0" y="0" width="960" height="540">
        <image href={frame.mask} width="960" height="540" preserveAspectRatio="xMidYMid slice" />
      </mask>
      <filter id="{uid}-blur"><feGaussianBlur stdDeviation="9" edgeMode="duplicate" /></filter>
    {/if}
  </defs>
  {#if picture.camera === 'blur'}
    <image href={frame.cam || frame.main} width="960" height="540" preserveAspectRatio="xMidYMid slice" filter="url(#{uid}-blur)" />
    <image href={frame.cam || frame.main} width="960" height="540" preserveAspectRatio="xMidYMid slice" mask="url(#{uid}-subject)" />
  {:else}
    <image href={frame.main} width="960" height="540" preserveAspectRatio="xMidYMid slice" />
    {#if frame.cam && picture.camera === 'cutout'}
      <g transform="translate({x} {y}) scale({width / 960})" mask="url(#{uid}-subject)">
        <image href={frame.cam} width="960" height="540" preserveAspectRatio="xMidYMid slice" />
      </g>
    {:else if frame.cam && picture.camera !== 'original'}
      <image href={frame.cam} {x} {y} {width} {height} preserveAspectRatio="xMidYMid slice" clip-path="url(#{uid}-crop)" />
    {/if}
  {/if}
  {#if picture.caption && text}
    {@const base = small ? 440 : 464}
    {#if picture.caption === 'clean'}
      {@const w = Math.min(924, font * (1 + text.length * 0.58))}
      <rect x={480 - w / 2} y={base - font * 1.04} width={w} height={font * 1.4} rx="7" fill="black" opacity=".68" />
    {/if}
    <text y={base} x="480" text-anchor="middle" font-size={font} font-weight={picture.caption === 'clean' ? 550 : 800} fill="white" stroke="black" stroke-width={picture.caption === 'clean' ? 0 : font / 9} stroke-linejoin="round" paint-order="stroke">
      {#each picture.words as word, i}<tspan fill={picture.caption === 'spoken' && i === picture.spoken ? accent : 'white'}>{i ? ' ' : ''}{frame.settings['captions.case'] === 'upper' ? word.toUpperCase() : word}</tspan>{/each}
    </text>
  {/if}
</svg>

<style>
  svg { width: 100%; height: 100%; display: block; pointer-events: none; }
</style>
