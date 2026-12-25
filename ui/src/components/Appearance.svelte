<script lang="ts">
  // Appearance: theme, density, contrast, motion. Each applies at once and is kept for this browser or app window.
  import { appearance, type Density, type ThemeSetting } from '../lib/theme.svelte';
  import { THEMES as PALETTES, type Mode } from '../lib/tokens';

  const THEMES: { id: ThemeSetting; label: string; shows: Mode[] }[] = [{ id: 'system', label: 'System', shows: ['dark', 'light'] }, { id: 'dark', label: 'Dark', shows: ['dark'] }, { id: 'light', label: 'Light', shows: ['light'] }];
  const DENSITIES: { id: Density; label: string }[] = [{ id: 'compact', label: 'Compact' }, { id: 'comfortable', label: 'Comfortable' }];
  /** Arrow keys move the choice, as in any radio group. */
  function arrows<T extends string>(e: KeyboardEvent, ids: T[], at: T, set: (v: T) => void) {
    const d = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const next = ids[(ids.indexOf(at) + d + ids.length) % ids.length];
    set(next);
    (e.currentTarget as HTMLElement).querySelector<HTMLElement>(`[data-id="${next}"]`)?.focus();
  }
</script>

<!-- a small window in the theme's own colours: the sidebar, the toolbar's line, two lines of text and the one main button -->
{#snippet mini(mode: Mode)}
  {@const p = PALETTES[mode]}
  <span class="half" style:--p-bg={p.bg} style:--p-surface={p.surface} style:--p-line={p.line} style:--p-text={p.text} style:--p-muted={p.muted}><i class="side"></i><i class="top"></i><i class="l1"></i><i class="l2"></i><i class="go"></i></span>
{/snippet}

<div class="set-rows">
  <div class="set-row tall">
    <div class="set-what"><span id="ap-theme">Theme</span><small>System follows this computer's light or dark setting.</small></div>
    <!-- svelte-ignore a11y_interactive_supports_focus -->
    <div class="themes" role="radiogroup" aria-labelledby="ap-theme" onkeydown={(e) => arrows(e, THEMES.map((t) => t.id), appearance.theme, (v) => appearance.setTheme(v))}>
      {#each THEMES as t (t.id)}
        <button class="theme" role="radio" data-id={t.id} aria-checked={appearance.theme === t.id} tabindex={appearance.theme === t.id ? 0 : -1} onclick={() => appearance.setTheme(t.id)}><span class="mini" data-mini={t.id} aria-hidden="true">{#each t.shows as m (m)}{@render mini(m)}{/each}</span>{t.label}</button>
      {/each}
    </div>
  </div>
  <div class="set-row">
    <div class="set-what"><span id="ap-density">Density</span><small>Comfortable makes the text one size larger.</small></div>
    <!-- svelte-ignore a11y_interactive_supports_focus -->
    <div class="seg" role="radiogroup" aria-labelledby="ap-density" onkeydown={(e) => arrows(e, DENSITIES.map((d) => d.id), appearance.density, (v) => appearance.setDensity(v))}>
      {#each DENSITIES as d (d.id)}
        <button role="radio" data-id={d.id} aria-checked={appearance.density === d.id} tabindex={appearance.density === d.id ? 0 : -1} onclick={() => appearance.setDensity(d.id)}>{d.label}</button>
      {/each}
    </div>
  </div>
  <div class="set-row">
    <div class="set-what"><span id="ap-contrast">Higher contrast</span><small>Stronger lines between panes and darker small text.</small></div>
    <button class="switch" role="switch" aria-labelledby="ap-contrast" aria-checked={appearance.contrast === 'more'} onclick={() => appearance.setContrast(appearance.contrast === 'more' ? 'normal' : 'more')}></button>
  </div>
  <div class="set-row">
    <div class="set-what"><span id="ap-motion">Reduce motion</span><small>Off follows this computer's setting.</small></div>
    <button class="switch" role="switch" aria-labelledby="ap-motion" aria-checked={appearance.motion === 'reduce'} onclick={() => appearance.setMotion(appearance.motion === 'reduce' ? 'system' : 'reduce')}></button>
  </div>
</div>

<style>
  /* three choices side by side, each a picture of the theme over its name */
  .tall { flex-direction: column; align-items: stretch; gap: var(--s-4); padding-bottom: var(--s-6); }
  .themes { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s-5); }
  .theme { display: grid; gap: var(--s-3); padding: var(--s-2); border: 0; border-radius: var(--r-md); background: transparent; color: var(--c-muted); font: inherit; text-align: center; }
  .theme:hover { color: var(--c-text); }
  .theme[aria-checked='true'] { color: var(--c-text); font-weight: 550; }
  .mini { display: flex; overflow: hidden; aspect-ratio: 16 / 9; border-radius: var(--r-sm); box-shadow: 0 0 0 1px var(--c-line-strong); }
  .theme[aria-checked='true'] .mini { box-shadow: 0 0 0 2px var(--c-accent); }
  .half { position: relative; flex: 1; min-width: 0; background: var(--p-surface); }
  .half i { position: absolute; display: block; }
  .side { inset: 0 auto 0 0; width: 22%; border-right: 1px solid var(--p-line); background: var(--p-bg); }
  .top { top: 18%; right: 0; left: 22%; border-top: 1px solid var(--p-line); }
  .l1 { top: 34%; left: 32%; width: 44%; height: 6%; border-radius: var(--r-xs); background: var(--p-text); }
  .l2 { top: 50%; left: 32%; width: 30%; height: 6%; border-radius: var(--r-xs); background: var(--p-muted); }
  .go { right: 10%; bottom: 14%; width: 22%; height: 14%; border-radius: var(--r-xs); background: var(--p-text); }
  /* System: the dark half and the light half of one window */
  [data-mini='system'] .half + .half .side { display: none; }
  [data-mini='system'] .half + .half .top { left: 0; }
  [data-mini='system'] .half + .half .l1, [data-mini='system'] .half + .half .l2 { left: 12%; }
  @media (max-width: 37.5em) { .themes { gap: var(--s-2); } }
</style>
