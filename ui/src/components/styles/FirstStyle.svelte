<script lang="ts">
  // Nobody has shared a style yet: what that would take, in three steps, and the way there.
  import { FILES_URL } from '../../lib/home';
  import Icon from '../Icon.svelte';
  import StyleDrawing from './StyleDrawing.svelte';
</script>

<section class="first enter" aria-labelledby="fs-title" data-testid="first-style">
  <div class="art" aria-hidden="true"><StyleDrawing facts={{ 'cut.max_pause': 0.6, 'captions.size': 0.1 }} kind="camera" /></div>
  <div class="say">
    <h2 id="fs-title">Share the first style</h2>
    <p>A style is how a video is cut: its pace, captions, camera moves and sound. Nobody has shared one here yet.</p>
    <ol>
      <li>Make a profile of your own, or open one you have.</li>
      <li>Choose “Share this style”. You see everything that becomes public before it does.</li>
      <li>Others can then find it here and try it on their own videos.</li>
    </ol>
    <div class="acts"><a class="btn primary" href="#/profiles">Open your profiles</a><a class="btn ghost" href={FILES_URL} target="_blank" rel="noopener noreferrer">What is in a style<Icon name="external" size={14} /></a></div>
  </div>
</section>

<style>
  .first { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); align-items: center; gap: var(--s-10); max-width: 960px; margin-top: var(--s-5); }
  .art { overflow: hidden; aspect-ratio: 16 / 9; border-radius: var(--r-md); box-shadow: 0 0 0 1px var(--c-line); }
  .say { display: grid; justify-items: start; gap: var(--s-5); }
  h2 { font-size: var(--fs-xl); line-height: var(--lh-xl); font-weight: var(--fw-xl); }
  p, li { color: var(--c-muted); text-wrap: pretty; }
  ol { display: grid; gap: var(--s-4); margin: 0; padding-left: var(--s-6); } li { padding-left: var(--s-2); }
  li::marker { color: var(--c-text); font-variant-numeric: tabular-nums; }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-4); margin-top: var(--s-3); }
  @media (max-width: 47.5em) { .first { grid-template-columns: minmax(0, 1fr); gap: var(--s-7); margin-top: 0; } }
</style>
