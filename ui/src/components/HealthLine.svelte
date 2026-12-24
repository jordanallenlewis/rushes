<script lang="ts">
  import { noticeLine } from '../lib/conversation';
  import { fmtTime, type RunView } from '../lib/runModel';
  import { stepName } from '../lib/stepNames';
  import Icon from './Icon.svelte';
  let { notice, show }: { notice: RunView['notices'][number]; show: (at: number) => void } = $props();
</script>

<div class="msg enter" data-testid="agent-notes">
  <small>Worth a look</small>
  <p>{noticeLine(notice.message)}</p>
  <div class="acts">
    {#if notice.video_t != null}
      {@const at = notice.video_t}
      <button class="btn sm ghost" onclick={() => show(at)}>Watch {fmtTime(at)}</button>
    {/if}
    <details class="more">
      <summary>Details <Icon name="chevron-down" size={12} /></summary>
      <p>{stepName(notice.stage)} · {notice.message}</p>
      {#if notice.fix}<code class="mono">{notice.fix}</code>{/if}
    </details>
  </div>
</div>

<style>
  code { display: block; margin-top: var(--s-2); overflow-wrap: anywhere; }
</style>
