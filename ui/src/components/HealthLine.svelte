<script lang="ts">
  import { fmtTime } from '../lib/runModel';
  import type { NoticeEntry } from '../lib/noticeLines';
  import { stepName } from '../lib/stepNames';
  import Icon from './Icon.svelte';
  let { entry, show }: { entry: NoticeEntry; show: (at: number) => void } = $props();
</script>

<div class="msg enter" data-testid="agent-notes">
  <small><span>Worth a look</span> · <span>{entry.stages.map(stepName).join(', ')}</span></small>
  <p>{entry.line}</p>
  <div class="acts">
    {#each entry.times as at (at)}
      <button class="btn sm ghost" onclick={() => show(at)}>Watch {fmtTime(at)}</button>
    {/each}
    <details class="more">
      <summary>Details <Icon name="chevron-down" size={12} /></summary>
      {#each entry.notices as notice, i (i)}
        <p>{stepName(notice.stage)}{notice.video_t != null ? ` at ${fmtTime(notice.video_t)}` : ''} · {notice.message}</p>
        {#if notice.fix && notice.fix !== entry.notices[i + 1]?.fix}<code class="mono">{notice.fix}</code>{/if}
      {/each}
    </details>
  </div>
</div>

<style>
  code { display: block; margin-top: var(--s-2); overflow-wrap: anywhere; }
</style>
