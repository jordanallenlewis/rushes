<script lang="ts">
  // Before "Publish": the title, the description, the chapters or the thumbnails are not those of the finished video
  // (#1117). Says why as `rushes publish` does, with the one button that brings them up to date.
  import type { RunRequest, Status } from '../lib/types';
  import Icon from './Icon.svelte';

  let { status, live, busy = false, onupdate }: { status: Status | null; live: boolean; busy?: boolean; onupdate?: (run: RunRequest) => void } = $props();
  const old = $derived(live ? undefined : status?.publish_outdated);
  const run = $derived(old?.run);
</script>

{#if old}
  <div class="notice" role="note" data-testid="publish-outdated">
    <Icon name="warn" size={16} />
    <p><b>Not ready to publish.</b> {old.why.charAt(0).toUpperCase()}{old.why.slice(1)}.{#if !run} This command brings them up to date: <code>{old.fix}</code>{/if}</p>
    {#if onupdate && run}<button class="btn" disabled={busy} onclick={() => onupdate(run)}>Bring them up to date</button>{/if}
  </div>
{/if}

<style>
  .notice { flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3) var(--s-4); margin: 12px 24px; padding: 8px 8px 8px 16px; border: 1px solid var(--c-line); border-radius: var(--r-md); background: var(--c-surface); font-size: var(--fs-sm); }
  .notice :global(svg) { flex: none; color: var(--c-warning); }
  .notice p { flex: 1 1 24ch; margin: 0; color: var(--c-muted); }
  .notice b { color: var(--c-text); font-weight: 600; }
  .notice code { overflow-wrap: anywhere; }
  .notice .btn { min-height: 44px; }
</style>
