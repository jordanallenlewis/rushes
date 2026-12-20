<script lang="ts">
  // Appearance: theme, density, contrast, motion. Each applies at once and is kept for this browser or app window.
  import { appearance, type Density, type ThemeSetting } from '../lib/theme.svelte';

  const THEMES: { id: ThemeSetting; label: string }[] = [{ id: 'system', label: 'System' }, { id: 'dark', label: 'Dark' }, { id: 'light', label: 'Light' }];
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

<div class="rows">
  <div class="row">
    <div class="what"><span id="ap-theme">Theme</span><small>System follows this computer's light or dark setting.</small></div>
    <!-- svelte-ignore a11y_interactive_supports_focus -->
    <div class="seg" role="radiogroup" aria-labelledby="ap-theme" onkeydown={(e) => arrows(e, THEMES.map((t) => t.id), appearance.theme, (v) => appearance.setTheme(v))}>
      {#each THEMES as t (t.id)}
        <button role="radio" data-id={t.id} aria-checked={appearance.theme === t.id} tabindex={appearance.theme === t.id ? 0 : -1} onclick={() => appearance.setTheme(t.id)}>{t.label}</button>
      {/each}
    </div>
  </div>
  <div class="row">
    <div class="what"><span id="ap-density">Density</span><small>Comfortable makes the text one size larger.</small></div>
    <!-- svelte-ignore a11y_interactive_supports_focus -->
    <div class="seg" role="radiogroup" aria-labelledby="ap-density" onkeydown={(e) => arrows(e, DENSITIES.map((d) => d.id), appearance.density, (v) => appearance.setDensity(v))}>
      {#each DENSITIES as d (d.id)}
        <button role="radio" data-id={d.id} aria-checked={appearance.density === d.id} tabindex={appearance.density === d.id ? 0 : -1} onclick={() => appearance.setDensity(d.id)}>{d.label}</button>
      {/each}
    </div>
  </div>
  <div class="row">
    <div class="what"><span id="ap-contrast">Higher contrast</span><small>Stronger lines between panes and darker small text.</small></div>
    <button class="switch" role="switch" aria-labelledby="ap-contrast" aria-checked={appearance.contrast === 'more'} onclick={() => appearance.setContrast(appearance.contrast === 'more' ? 'normal' : 'more')}></button>
  </div>
  <div class="row">
    <div class="what"><span id="ap-motion">Reduce motion</span><small>Off follows this computer's setting.</small></div>
    <button class="switch" role="switch" aria-labelledby="ap-motion" aria-checked={appearance.motion === 'reduce'} onclick={() => appearance.setMotion(appearance.motion === 'reduce' ? 'system' : 'reduce')}></button>
  </div>
</div>

<style>
  .rows { display: flex; flex-direction: column; }
  .row { display: flex; align-items: center; justify-content: space-between; gap: var(--s-6); min-height: var(--h-touch); padding: var(--s-3) 0; }
  .row + .row { border-top: 1px solid var(--c-line); }
  .what { display: flex; flex-direction: column; min-width: 0; }
  small { color: var(--c-muted); }
</style>
