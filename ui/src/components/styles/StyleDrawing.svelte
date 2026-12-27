<script lang="ts">
  // A style without a sample yet, drawn from its settings (lib/styleDrawing.ts): the picture in its shape, its captions in
  // their own letters, size, colour and place, and below it the pieces it cuts the video into.
  import { drawing, HIGH, WIDE } from '../../lib/styleDrawing';
  import type { StyleFacts } from '../../lib/types';
  let { facts, kind }: { facts: StyleFacts; kind: string } = $props();
  const d = $derived(drawing(facts)); const b = $derived(d.box);
  const tall = $derived(b.h > b.w);
  const uid = $props.id();
</script>

<svg viewBox="0 0 {WIDE} {HIGH}" preserveAspectRatio="xMidYMid meet" aria-hidden="true">
  <clipPath id="{uid}-c"><rect x={b.x} y={b.y} width={b.w} height={b.h} rx="2" /></clipPath>
  <linearGradient id="{uid}-l" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color={d.paint.light} /><stop offset="1" stop-color={d.paint.dark} /></linearGradient>
  <g clip-path="url(#{uid}-c)">
    <rect x={b.x} y={b.y} width={b.w} height={b.h} fill="url(#{uid}-l)" />
    {#if kind === 'screen'}
      <rect fill={d.paint.near} x={b.x + b.w * 0.1} y={b.y + b.h * 0.12} width={b.w * 0.8} height={b.h * 0.6} rx="1.5" />
      <rect fill={d.paint.far} x={b.x + b.w * 0.14} y={b.y + b.h * 0.2} width={b.w * 0.18} height={b.h * 0.46} rx="0.8" />
      {#each [0.22, 0.32, 0.42, 0.52] as y, i (y)}<rect fill={d.paint.far} x={b.x + b.w * 0.37} y={b.y + b.h * y} width={b.w * (i % 2 ? 0.3 : 0.46)} height={b.h * 0.045} rx="0.6" />{/each}
    {:else if kind === 'podcast'}
      {#each [0.25, 0.75] as x (x)}
        <circle fill={d.paint.near} cx={b.x + b.w * x} cy={b.y + b.h * 0.4} r={Math.min(b.w * 0.14, b.h * 0.15)} />
        <ellipse fill={d.paint.near} cx={b.x + b.w * x} cy={b.y + b.h} rx={b.w * 0.22} ry={b.h * 0.36} />
      {/each}
    {:else if kind === 'narrated'}
      <circle fill={d.paint.near} cx={b.x + b.w * 0.76} cy={b.y + b.h * 0.24} r={Math.min(b.w, b.h) * 0.08} />
      <path fill={d.paint.far} d="M{b.x} {b.y + b.h} V{b.y + b.h * 0.56} L{b.x + b.w * 0.28} {b.y + b.h * 0.3} L{b.x + b.w * 0.52} {b.y + b.h * 0.6} L{b.x + b.w * 0.72} {b.y + b.h * 0.42} L{b.x + b.w} {b.y + b.h * 0.64} V{b.y + b.h} Z" />
      <path fill={d.paint.near} d="M{b.x} {b.y + b.h} V{b.y + b.h * 0.8} L{b.x + b.w * 0.4} {b.y + b.h * 0.62} L{b.x + b.w} {b.y + b.h * 0.84} V{b.y + b.h} Z" />
    {:else}
      {#if d.soft}{#each [[0.14, 0.24, 0.07], [0.3, 0.12, 0.05], [0.82, 0.2, 0.08], [0.9, 0.46, 0.05]] as [x, y, r] (x)}<circle fill={d.paint.soft} opacity="0.45" cx={b.x + b.w * x} cy={b.y + b.h * y} r={b.h * r} />{/each}{/if}
      <!-- somebody in front of the camera, closer in a style that moves in -->
      <circle fill={d.paint.near} cx={WIDE / 2} cy={b.y + b.h * 0.37} r={b.h * (tall ? 0.12 : 0.17) * d.close} />
      <ellipse fill={d.paint.near} cx={WIDE / 2} cy={b.y + b.h * 1.06} rx={b.h * (tall ? 0.24 : 0.38) * d.close} ry={b.h * (tall ? 0.44 : 0.42) * d.close} />
    {/if}
    {#if d.captions}{@const c = d.captions}
      {#each c.lines as line, i (i)}
        {#if c.back}<rect fill={d.paint.back} x={WIDE / 2 - line.w / 2 - c.size * 0.35} y={line.y - c.size * 0.95} width={line.w + c.size * 0.7} height={c.size * 1.28} rx={c.size * 0.12} fill-opacity={c.back} />{/if}
        <text x={WIDE / 2} y={line.y} text-anchor="middle" font-size={c.size} font-weight={c.weight} fill={c.fill} stroke={c.edge} stroke-width={c.edgeWidth} style:font-family="'{c.font}', 'Inter Variable', sans-serif">{#each line.words as word, n (n)}<tspan fill={word.lit ? c.accent : c.fill}>{n ? ' ' : ''}{word.text}</tspan>{/each}</text>
      {/each}
    {/if}
  </g>
  {#each d.cuts as cut, i (i)}<rect class="cut" class:first={i === 0} x={cut.x} y="81" width={cut.w} height="4" rx="0.8" />{/each}
</svg>

<style>
  svg { display: block; width: 100%; height: 100%; background: var(--c-raised); }
  text { paint-order: stroke; stroke-linejoin: round; white-space: pre; }
  .cut { fill: var(--c-line-strong); }
  .cut.first { fill: var(--c-muted); }
</style>
