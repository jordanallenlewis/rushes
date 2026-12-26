<script lang="ts">
  // The way in without a recording (#904): one sentence becomes a script, a voice and a storyboard.
  import { app } from '../lib/app.svelte';
  import { autonomy } from '../lib/autonomy.svelte';

  let { take }: { take: string } = $props();
  let idea = $state('');
  let starting = $state(false);
  const PROFILE = 'idea';
  const actions = {
    'hands-on': 'Write the script',
    guided: 'Make a storyboard from it',
    'hands-off': 'Make the video',
  };

  async function start() {
    if (!idea.trim() || starting) return;
    starting = true;
    try {
      await app.client.ideaNew(take, idea.trim(), PROFILE, autonomy.level);
      app.go({ view: 'storyboard', take, profile: PROFILE, section: undefined });
    } catch (e) { app.error(e, 'Could not start'); } finally { starting = false; }
  }
</script>

<form class="idea" aria-labelledby="idea-title" onsubmit={(e) => { e.preventDefault(); void start(); }}>
  <h3 id="idea-title">No footage?</h3>
  <label for="idea-text">Say in one sentence what the video should be</label>
  <textarea class="input" id="idea-text" rows="2" maxlength="2000" bind:value={idea}></textarea>
  <div><p>{#if autonomy.level === 'hands-on'}Read and change the script before Rushes speaks it.
    {:else if autonomy.level === 'hands-off'}Rushes makes the video without waiting for approval.
    {:else}You can review the storyboard before Rushes makes the video.{/if}</p>
    <button class="btn" disabled={!idea.trim() || starting}>{starting ? 'Starting…' : actions[autonomy.level]}</button></div>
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
