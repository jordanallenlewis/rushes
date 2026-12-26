<script lang="ts">
  // The way in without a recording (#904): one sentence becomes a script, a voice and a storyboard.
  import { app } from '../lib/app.svelte';

  let { take }: { take: string } = $props();
  let idea = $state('');
  let starting = $state(false);
  const PROFILE = 'idea';

  async function start() {
    if (!idea.trim() || starting) return;
    starting = true;
    try {
      await app.client.ideaNew(take, idea.trim(), PROFILE);
      app.go({ view: 'storyboard', take, profile: PROFILE, section: undefined });
    } catch (e) { app.error(e, 'Could not start'); } finally { starting = false; }
  }
</script>

<form class="idea" aria-labelledby="idea-title" onsubmit={(e) => { e.preventDefault(); void start(); }}>
  <h3 id="idea-title">No footage?</h3>
  <label for="idea-text">Say in one sentence what the video should be</label>
  <textarea class="input" id="idea-text" rows="2" maxlength="2000" bind:value={idea}></textarea>
  <div><p>Rushes speaks it and shows it, and you see a storyboard first. Without an AI service it says only your own words.</p>
    <button class="btn" disabled={!idea.trim() || starting}>{starting ? 'Starting…' : 'Make a storyboard from it'}</button></div>
</form>

<style>
  .idea { display: grid; gap: var(--s-3); min-width: 0; }
  h3 { font-size: var(--fs-md); }
  p { color: var(--c-muted); }
  /* the frame of the page's other fields */
  textarea { display: block; width: 100%; height: auto; min-height: var(--h-touch); padding: var(--s-4); border: 1px solid var(--c-line-strong); background: var(--c-bg); resize: none; field-sizing: content; line-height: var(--lh-md); }
  div { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--s-4); }
  @media (max-width: 700px) { .btn { width: 100%; } }
</style>
