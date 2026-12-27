<script lang="ts">
  // Before "Publish": the title, the description, the chapters, the captions or the thumbnails are not those of the
  // finished video (#1117), the Shorts are not (#1115), or changes wait that this video does not have. Says why as `rushes publish` does, with the
  // one button that puts it right.
  import type { RunRequest, Status } from '../lib/types';
  import Icon from './Icon.svelte';

  /** `waiting`: say as well that changes wait. Not where they are being made. */
  let { status, live, busy = false, waiting = false, onupdate }: { status: Status | null; live: boolean; busy?: boolean; waiting?: boolean; onupdate?: (run: RunRequest) => void } = $props();
  const notes = $derived([
    { id: 'publish-outdated', icon: 'warn' as const, title: 'Not ready to publish.', about: status?.publish_outdated, how: 'To bring them up to date:', button: 'Bring them up to date' },
    { id: 'shorts-outdated', icon: 'warn' as const, title: 'Do not post these Shorts yet.', about: status?.shorts_outdated, how: 'To make them again:', button: 'Make the Shorts again' },
    { id: 'publish-waits', icon: 'clock' as const, title: '', about: waiting ? status?.publish_waits : undefined, how: 'To make them:', button: 'Update the video' },
  ]);
</script>

{#each notes as { id, icon, title, about, how, button } (id)}
  {#if about && !live}
    {@const run = about.run}
    <div class="notice" class:warn={icon === 'warn'} role="note" data-testid={id}>
      <Icon name={icon} size={16} />
      <p>{#if title}<b>{title}</b>{' '}{/if}{about.why.charAt(0).toUpperCase()}{about.why.slice(1)}.{#if !run}{' '}{how} <code>{about.fix}</code>{/if}</p>
      {#if onupdate && run}<button class="btn" disabled={busy} onclick={() => onupdate(run)}>{button}</button>{/if}
    </div>
  {/if}
{/each}

<style>
  .notice { flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3) var(--s-4); margin: 12px 24px; padding: 8px 8px 8px 16px; border: 1px solid var(--c-line); border-radius: var(--r-md); background: var(--c-surface); font-size: var(--fs-sm); }
  .notice :global(svg) { flex: none; color: var(--c-muted); }
  .notice.warn :global(svg) { color: var(--c-warning); }
  .notice p { flex: 1 1 24ch; margin: 0; color: var(--c-muted); }
  .notice b { color: var(--c-text); font-weight: 600; }
  .notice code { overflow-wrap: anywhere; }
  .notice .btn { min-height: 44px; }
</style>
