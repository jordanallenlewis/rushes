<script lang="ts">
  import { profileName } from '../../lib/home';
  import { setupTaste as taste } from '../../lib/setupTaste.svelte';
  import Icon from '../Icon.svelte';
  import Interview from './Interview.svelte';

  const descriptions: Record<string, string> = {
    'talking-head': 'Natural pauses and clear captions.',
    'screen-tutorial': 'Your camera beside what you show.',
    'short-vertical': 'A tighter cut for a phone screen.',
  };
  // Revisit a saved copy in the slot of its base taste, keeping the other two available.
  const names = $derived(Object.hasOwn(descriptions, taste.chosen)
    ? Object.keys(descriptions).map(id => id === taste.chosen ? taste.profile : id)
    : [taste.profile, 'talking-head', 'screen-tutorial']);
  let playing = $state<boolean | undefined>();
  let running = $state([false, false, false]);
</script>

<div class="examples" role="group" aria-label="Preview a taste">
  {#each names as name, i (name)}
    {@const selected = name === taste.profile}
    {@const base = selected ? taste.chosen : name}
    {@const facts = selected ? taste.facts : taste.styles.find(p => p.name === name)?.facts ?? {}}
    <label>
      <input class="sr-only" type="radio" name="example" checked={selected} onchange={() => taste.select(name)} />
      <span class="sample">
        <Interview name={base} {facts} {playing} bind:running={running[i]} />
      </span>
      <span class="info">
        <strong><span class="pick">{#if selected}<Icon name="check" size={14} />{/if}</span>{profileName(name)}</strong>
        <span>{descriptions[base] ?? 'Your saved settings.'}</span>
      </span>
    </label>
  {/each}
</div>
<div class="control">
  <button class="btn ghost sm" onclick={() => playing = !running.some(Boolean)}>
    <Icon name={running.some(Boolean) ? 'pause' : 'play'} size={14} />{running.some(Boolean) ? 'Pause previews' : 'Play previews'}
  </button>
</div>

<style>
  .examples { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s-7); }
  label { min-width: 0; cursor: pointer; display: flex; flex-direction: column; gap: var(--s-6); }
  .sample { display: block; contain: size; width: 100%; aspect-ratio: 16 / 10; background: var(--c-raised); border-radius: var(--r-lg); outline: 1px solid var(--c-line); }
  label:hover .sample { outline-color: var(--c-line-strong); }
  input:checked + .sample { outline: 2px solid var(--c-you); outline-offset: 3px; }
  input:focus-visible + .sample { box-shadow: 0 0 0 8px var(--c-bg), 0 0 0 10px var(--c-focus); }
  .info { display: grid; gap: var(--s-2); color: var(--c-muted); }
  strong { display: flex; align-items: center; gap: var(--s-4); font-size: var(--fs-xl); color: var(--c-text); }
  .pick { display: grid; place-items: center; width: 18px; height: 18px; border: 1px solid var(--c-line-strong); border-radius: 50%; }
  input:checked ~ .info .pick { background: var(--c-you); color: var(--c-bg); border: 0; }
  .control { display: flex; justify-content: center; margin-top: var(--s-5); color: var(--c-muted); }
  @media (max-width: 780px) {
    .examples { grid-template-columns: minmax(0, 1fr); }
    label { display: grid; grid-template-columns: 48% 1fr; align-items: center; gap: var(--s-6); }
    .sample { aspect-ratio: 3/2; }
    .info { font-size: var(--fs-sm); }
    strong { font-size: var(--fs-md); line-height: 1.25; }
    .pick { flex: none; }
  }
</style>
