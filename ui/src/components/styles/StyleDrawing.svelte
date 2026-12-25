<script lang="ts">
  // A style without a sample yet: its shape, its captions and how often it cuts, drawn from its settings.
  import { isTall } from '../../lib/styleWords';
  import type { StyleFacts } from '../../lib/types';
  let { facts, kind }: { facts: StyleFacts; kind: string } = $props();
  const n = (k: string, or: number) => (typeof facts[k] === 'number' ? (facts[k] as number) : or);
  const tall = $derived(isTall(facts));
  const box = $derived.by(() => {
    const ratio = Math.min(2.6, Math.max(0.5, n('render.width', 1920) / n('render.height', 1080)));
    const h = Math.min(66, 132 / ratio); const w = h * ratio;
    return { x: 80 - w / 2, y: 10 + (66 - h) / 2, w, h };
  });
  const words = $derived(facts['captions.burn'] === false || facts['captions.mode'] === 'off' ? null : {
    h: Math.min(12, Math.max(2.6, n('captions.size', 0.078) * box.h * 0.8)), w: Math.min(box.w * 0.82, n('captions.max_chars', 32) * n('captions.size', 0.078) * box.h * 0.42),
    y: box.y + Math.min(0.92, n('captions.position', 0.879)) * box.h,
  });
  const cuts = $derived.by(() => { const every = Math.min(40, Math.max(9, n('cut.max_pause', 0.9) * 26)); const out: number[] = []; for (let x = 14; x < 146; x += every * (0.75 + 0.5 * Math.abs(Math.sin(x)))) out.push(x); return out; });
  const uid = $props.id();
</script>

<svg viewBox="0 0 160 90" preserveAspectRatio="xMidYMid meet" aria-hidden="true">
  <clipPath id="{uid}-c"><rect x={box.x} y={box.y} width={box.w} height={box.h} rx="2" /></clipPath>
  <rect class="frame" x={box.x} y={box.y} width={box.w} height={box.h} rx="2" />
  <g clip-path="url(#{uid}-c)">
    {#if kind === 'screen'}
      <rect class="shape" x="{box.x + box.w * 0.1}" y="{box.y + box.h * 0.14}" width={box.w * 0.8} height={box.h * 0.62} rx="1.5" />
      <rect class="frame" x="{box.x + box.w * 0.15}" y="{box.y + box.h * 0.24}" width={box.w * 0.18} height={box.h * 0.42} />
    {:else if kind === 'narrated'}
      <path class="shape" d="M{box.x} {box.y + box.h} V{box.y + box.h * 0.62} L{box.x + box.w * 0.28} {box.y + box.h * 0.34} L{box.x + box.w * 0.52} {box.y + box.h * 0.66} L{box.x + box.w * 0.72} {box.y + box.h * 0.46} L{box.x + box.w} {box.y + box.h * 0.7} V{box.y + box.h} Z" />
    {:else}
      <circle class="shape" cx="80" cy={box.y + box.h * 0.36} r={box.h * (tall ? 0.13 : 0.19)} />
      <ellipse class="shape" cx="80" cy={box.y + box.h * 1.04} rx={box.h * (tall ? 0.25 : 0.42)} ry={box.h * (tall ? 0.46 : 0.42)} />
    {/if}
    {#if words}<rect class="words" x={80 - words.w / 2} y={words.y - words.h / 2} width={words.w} height={words.h} rx="0.8" />{/if}
  </g>
  {#each cuts as x, i (i)}<rect class="cut" {x} y="82" width={Math.max(1.5, (cuts[i + 1] ?? 146) - x - 1.5)} height="2.4" rx="0.6" />{/each}
</svg>

<style>
  svg { display: block; width: 100%; height: 100%; background: var(--c-raised); }
  .frame { fill: var(--c-surface); stroke: var(--c-line); stroke-width: 0.6; }
  .shape { fill: var(--c-hover); }
  .words { fill: var(--c-text); }
  .cut { fill: var(--c-line-strong); }
</style>
