<script lang="ts">
  import { theme, THEME_CHOICES } from '../lib/theme.svelte';
  const uid = $props.id();
</script>

<fieldset class="panel">
  <legend class="sr-only">Light or dark</legend>
  {#each THEME_CHOICES as c (c.id)}
    <label><input type="radio" name="{uid}-theme" value={c.id} checked={theme.choice === c.id} onchange={() => theme.set(c.id)} />{c.label}</label>
  {/each}
</fieldset>

<style>
  fieldset { margin: 0; display: flex; flex-wrap: wrap; gap: var(--s-8) var(--s-24); padding: var(--s-16) var(--s-24); }
  label { display: inline-flex; align-items: center; gap: var(--s-8); min-height: 24px; cursor: pointer; }
  input { accent-color: var(--c-accent); margin: 0; }
  @media (max-width: 600px) { fieldset { flex-direction: column; padding: var(--s-16); } }
  @media (pointer: coarse) { label { min-height: 44px; } }
</style>
