<script lang="ts">
  // Drawing a note on the paused frame (#601): a drag draws a circle, a box or an arrow, in fractions of the picture
  // (this layer covers the picture and zooms with it). The notes drawn on this frame show again here.
  import { pictureRect, shapeFrom } from '../lib/noteMark';
  import type { FeedbackNote, NoteMark, NoteShape } from '../lib/types';

  type Shape = Pick<NoteMark, 'shape' | 'x0' | 'y0' | 'x1' | 'y1'>;
  let {
    marking = false, shape = 'circle', draft = $bindable(null), shown = [], aspect,
  }: {
    marking?: boolean;
    shape?: NoteShape;
    draft?: Shape | null;
    shown?: FeedbackNote[];
    /** The video's width / height: a vertical or cropped master sits inside bars, and a mark is on the picture. */
    aspect?: number;
  } = $props();

  let el = $state<HTMLDivElement | null>(null);
  let cw = $state(0);
  let ch = $state(0);
  let from: { x: number; y: number } | null = null;
  const MIN = 0.01; // a press without a drag draws nothing
  // the picture inside the layer, in layer pixels: the drawing and the saved marks sit on it, not on the bars
  const pic = $derived(pictureRect({ left: 0, top: 0, width: cw, height: ch }, aspect));
  const onPicture = () => pictureRect(el!.getBoundingClientRect(), aspect);

  function down(e: PointerEvent) {
    if (!marking || !el) return;
    e.stopPropagation(); // not a pan of the picture
    e.preventDefault();
    el.setPointerCapture(e.pointerId);
    from = { x: e.clientX, y: e.clientY };
    draft = shapeFrom(shape, onPicture(), from, from);
  }
  function move(e: PointerEvent) {
    if (!from || !el) return;
    e.stopPropagation();
    draft = shapeFrom(shape, onPicture(), from, { x: e.clientX, y: e.clientY });
  }
  function up(e: PointerEvent) {
    if (!from) return;
    e.stopPropagation();
    from = null;
    if (draft && Math.abs(draft.x1 - draft.x0) < MIN && Math.abs(draft.y1 - draft.y0) < MIN) draft = null;
  }
  const head = (m: Shape) => {
    const a = Math.atan2(m.y1 - m.y0, m.x1 - m.x0);
    const k = 0.035;
    return [a - 0.45, a + 0.45].map((b) => `${m.x1 - k * Math.cos(b)},${m.y1 - k * Math.sin(b)}`).join(' ') + ` ${m.x1},${m.y1}`;
  };
</script>

{#snippet drawn(m: Shape, kind: string)}
  {#if m.shape === 'circle'}
    <ellipse class={kind} cx={(m.x0 + m.x1) / 2} cy={(m.y0 + m.y1) / 2} rx={Math.abs(m.x1 - m.x0) / 2} ry={Math.abs(m.y1 - m.y0) / 2} />
  {:else if m.shape === 'box'}
    <rect class={kind} x={Math.min(m.x0, m.x1)} y={Math.min(m.y0, m.y1)} width={Math.abs(m.x1 - m.x0)} height={Math.abs(m.y1 - m.y0)} />
  {:else}
    <line class={kind} x1={m.x0} y1={m.y0} x2={m.x1} y2={m.y1} /><polygon class="{kind} tip" points={head(m)} />
  {/if}
{/snippet}

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="marks" class:on={marking} bind:this={el} bind:clientWidth={cw} bind:clientHeight={ch} data-testid="marks" onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up}>
  <div class="pic" style="left:{pic.left}px;top:{pic.top}px;width:{pic.width}px;height:{pic.height}px">
    <svg viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
      {#each shown as n, i (i)}{#if n.mark}{@render drawn(n.mark, 'saved')}{/if}{/each}
      {#if draft}{@render drawn(draft, 'draft')}{/if}
    </svg>
    {#each shown as n, i (i)}
      {#if n.mark}
        <span class="say" style="left:{Math.min(n.mark.x0, n.mark.x1) * 100}%;top:{Math.max(n.mark.y0, n.mark.y1) * 100}%">{n.text}</span>
      {/if}
    {/each}
  </div>
</div>

<style>
  .marks { position: absolute; inset: 0; z-index: 2; pointer-events: none; }
  .marks.on { pointer-events: auto; cursor: crosshair; touch-action: none; }
  .pic { position: absolute; }
  svg { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; }
  ellipse, rect, line, polygon { fill: none; stroke: var(--c-accent); stroke-width: 2.5; vector-effect: non-scaling-stroke; }
  .tip { fill: var(--c-accent); }
  .draft { stroke-dasharray: 6 4; }
  .tip.draft { stroke-dasharray: none; }
  .say { position: absolute; max-width: 40%; margin-top: 4px; padding: 1px 6px; border-radius: var(--r-xs); background: var(--c-media-scrim); color: var(--c-on-media); font-size: var(--fs-sm); overflow: hidden; text-overflow: ellipsis; white-space: var(--one-line); pointer-events: none; }
</style>
