<script lang="ts">
  import { TOPICS } from '../lib/noticeModel';
  import { notices } from '../lib/notices.svelte';
</script>

<p class="lede">Notices show up for a moment, at the top right where nothing important is covered, and the bell keeps them. What goes wrong and the answer to what you just did always show.</p>
<div class="set-rows airy">
  {#each TOPICS as t (t.id)}
    <div class="set-row">
      <div class="set-what"><span id="nt-{t.id}">{t.label}</span><small id="nt-{t.id}-what">{t.about}</small></div>
      <button class="switch" role="switch" aria-labelledby="nt-{t.id}" aria-describedby="nt-{t.id}-what" aria-checked={!notices.off.includes(t.id)} onclick={() => notices.setOff(t.id, !notices.off.includes(t.id))}></button>
    </div>
  {/each}
</div>
<p class="foot">A kind you switch off is still in the bell's list, without the mark.</p>

<style>
  .lede { margin: calc(-1 * var(--s-3)) 0 var(--s-6); color: var(--c-muted); text-wrap: pretty; }
  .foot { margin-top: var(--s-5); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
</style>
