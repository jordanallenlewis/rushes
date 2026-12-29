<script lang="ts">
  // A known fraction is the completed share. With no total, leave the progress element indeterminate.
  let { label, fraction = null, done = 0, total = 0, text = '', paused = false }: {
    label: string; fraction?: number | null; done?: number; total?: number | null; text?: string; paused?: boolean;
  } = $props();
  const max = $derived(fraction !== null ? 100 : total || 0);
  const value = $derived(max > 0 ? Math.max(0, Math.min(max, fraction !== null ? fraction * 100 : done)) : undefined);
</script>

<div class="transfer">
  <div class="track" class:paused>
    {#if value === undefined}
      <progress aria-label={label} aria-valuetext={text || undefined}></progress>
    {:else}
      <progress aria-label={label} aria-valuetext={text || undefined} {max} {value}></progress>
    {/if}
    <i class:moving={value === undefined} style:width={value === undefined ? undefined : `${value / max * 100}%`}></i>
  </div>
  {#if text}<p aria-live="off">{text}</p>{/if}
</div>

<style>
  .transfer { width: 100%; min-width: 0; margin-block-start: var(--s-3); }
  .track { position: relative; height: 4px; border-radius: var(--r-xs); overflow: hidden; background: var(--c-line); }
  progress { position: absolute; inset: 0; width: 100%; height: 100%; appearance: none; background: transparent; border: none; }
  progress::-webkit-progress-bar, progress::-webkit-progress-value { background: transparent; }
  progress::-moz-progress-bar { background: transparent; }
  i { display: block; height: 100%; border-radius: inherit; background: var(--c-text); transition: width var(--m-progress) linear; }
  .moving { width: 30%; animation: slide 2s ease-in-out infinite alternate; }
  .paused .moving { animation: none; width: 100%; opacity: .25; }
  @keyframes slide { to { transform: translateX(233.33%); } }
  @media (prefers-reduced-motion: reduce) {
    i { transition: none; }
    .moving { animation: none; width: 100%; opacity: .4; }
  }
  p { margin: var(--s-2) 0 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); font-variant-numeric: tabular-nums; }
</style>
