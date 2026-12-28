<script lang="ts">
  // Subtitles in the picture: automatic, on or off. One line under it says what the choice means.
  import { SUBTITLES } from '../lib/subtitles';
  import type { LegacyCaptions, Subtitles } from '../lib/types';
  let { value, onpick, legacy, hasParts = false, heading = false }: { value: Subtitles; legacy?: LegacyCaptions; hasParts?: boolean; onpick: (v: Subtitles) => void; /** The start page: the name in the size of the other questions. */ heading?: boolean } = $props();
  const uid = $props.id();
  const old = { on: 'Subtitles in the video and its Shorts.', shorts: 'Subtitles in Shorts only.', off: 'No subtitles or subtitle files.' };
  const says = $derived(legacy ? old[legacy] : SUBTITLES.find((c) => c.id === value)?.says ?? '');
  function keys(e: KeyboardEvent) {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    e.stopPropagation();
    const next = (SUBTITLES.findIndex((c) => c.id === value) + step + SUBTITLES.length) % SUBTITLES.length;
    (e.currentTarget as HTMLElement).querySelectorAll<HTMLElement>('[role="radio"]')[next]?.focus();
    onpick(SUBTITLES[next].id);
  }
</script>

<div class="subtitles" class:heading>
  <span class="name" id="{uid}-name">Subtitles</span>
  <!-- svelte-ignore a11y_interactive_supports_focus -->
  <div class="seg" role="radiogroup" aria-labelledby="{uid}-name" aria-describedby="{uid}-says" onkeydown={keys}>
    {#each SUBTITLES as c (c.id)}<button type="button" role="radio" aria-checked={!legacy && value === c.id} tabindex={value === c.id ? 0 : -1} onclick={() => onpick(c.id)}>{c.label}</button>{/each}
  </div>
  <p id="{uid}-says" aria-live="polite">{hasParts ? 'Some parts have their own setting.' : says}</p>
</div>

<style>
  .subtitles { display: grid; justify-items: start; gap: var(--s-2); min-width: 0; font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .name, p { color: var(--c-muted); }
  p { margin: 0; }
  .heading { gap: var(--s-4); }
  .heading .name { color: var(--c-text); font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: 600; }
</style>
