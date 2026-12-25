<script lang="ts">
  // The run folders of this take (one per profile): which one is shown, which is running, when each last ran (#16).
  import { tick } from 'svelte';
  import { profileName } from '../lib/home';
  import { app } from '../lib/app.svelte';
  import { ago, runStatusText } from '../lib/runs';
  import { roving } from '../lib/roving';
  import type { TakeRuns } from '../lib/takeRuns.svelte';
  import Icon from './Icon.svelte';
  import { closeOnLeave } from '../lib/focusTrap';

  let { profile, runs }: { profile: string; runs: TakeRuns } = $props();
  let open = $state(false);
  let root = $state<HTMLElement | null>(null);
  let button = $state<HTMLButtonElement>();
  const cur = $derived(runs.row(profile));

  function toggle() {
    open = !open;
    if (open) void tick().then(() => (root?.querySelector<HTMLElement>('[role="option"][aria-selected="true"]') ?? root?.querySelector<HTMLElement>('[role="option"]'))?.focus());
  }
  /** A phone hides the button; there the menu opened the list. */
  const back = () => (button?.checkVisibility?.() === false ? document.querySelector<HTMLElement>('.more-wrap > button') : button)?.focus();
  function pick(p: string) {
    open = false;
    back();
    if (p !== profile) app.go({ profile: p, view: app.route.view === 'outputs' || app.route.view === 'storyboard' ? app.route.view : 'run' });
  }
  function outside(e: PointerEvent) {
    if (open && root && !root.contains(e.target as Node)) open = false;
  }
  function key(e: KeyboardEvent) {
    if (open && e.key === 'Escape') {
      open = false;
      e.stopPropagation();
      back();
    }
  }
</script>

<svelte:window onpointerdown={outside} onkeydown={key} />

<div class="sw" bind:this={root} use:closeOnLeave={() => (open = false)}>
  <button class="cur" bind:this={button} aria-haspopup="listbox" aria-expanded={open} aria-label="Run: {profileName(profile)}{runs.rows.length > 1 ? `, ${runs.rows.length} runs` : ''}{cur ? `, ${runStatusText(cur)}` : ''}. Choose another run of this project" onclick={toggle}>
    <i class="dot {cur?.running ? 'live' : (cur?.status === 'failed' ? 'warning' : (cur?.status ?? 'none'))}"></i>
    <span class="p" title={profile}>{profileName(profile)}</span>
    {#if runs.rows.length > 1}<span class="n num">{runs.rows.length} runs</span>{/if}
    <Icon name="down" size={14} />
  </button>
  {#if open}
    <div class="pop panel" role="listbox" aria-label="Runs of this project" use:roving>
      {#if !runs.rows.length}
        <p class="empty">No runs yet. Press Start to make the first one.</p>
      {/if}
      {#each runs.ordered as r (r.profile)}
        <button role="option" aria-selected={r.profile === profile} class:on={r.profile === profile} onclick={() => pick(r.profile)}>
          <i class="dot {r.running ? 'live' : r.status === 'failed' ? 'warning' : r.status}"></i>
          <span class="txt">
            <b>{r.name && r.name_source !== 'take' ? r.name : profileName(r.profile)}</b>
            <small>{#if r.name && r.name_source !== 'take'}{profileName(r.profile)}{' · '}{/if}{runStatusText(r)}{#if runs.times[r.profile]}{` · ${ago(runs.times[r.profile])}`}{/if}{#if r.master}{' · master'}{/if}</small>
          </span>
          {#if r.running}<span class="live-tag">Live</span>{/if}
        </button>
      {/each}
    </div>
  {/if}
</div>

<style>
  .sw { position: relative; min-width: 0; }
  .cur { max-width: 100%; }
  .p { overflow: hidden; text-overflow: ellipsis; }
  .n { flex: none; }
  @media (min-width: 37.5625em) and (max-width: 48em) { .cur .n { display: none; } } /* no room beside the actions of a small window; the list says it */
  /* the last crumb of the toolbar: it reads as part of the path and opens the list of runs */
  .cur { display: inline-flex; align-items: center; gap: var(--s-3); height: var(--h-sm); padding: 0 var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-text); font-size: var(--fs-md); white-space: nowrap; }
  .cur:hover, .cur[aria-expanded='true'] { background: var(--c-hover); }
  .cur .n { color: var(--c-muted); }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--c-faint); flex: none; }
  .dot.live { background: var(--c-text); box-shadow: 0 0 0 3px var(--c-hover); }
  .dot.done { background: var(--c-success); }
  .dot.warning, .dot.partial { background: transparent; box-shadow: inset 0 0 0 2px var(--c-warning); }
  .pop { position: absolute; top: calc(100% + 6px); left: 0; z-index: 30; min-width: min(20rem, calc(100vw - 20px)); max-width: calc(100vw - 20px); padding: 6px; display: grid; gap: 2px; box-shadow: var(--e-pop); }
  .pop button { display: flex; align-items: center; gap: 12px; min-height: 52px; padding: 6px 12px; border: none; border-radius: var(--r-sm); background: transparent; color: var(--c-text); text-align: left; }
  .pop button:hover, .pop button.on { background: var(--c-raised); }
  .txt { display: grid; gap: 2px; flex: 1; min-width: 0; }
  .txt small { color: var(--c-muted); font-size: var(--fs-sm); }
  .txt b { overflow: hidden; text-overflow: ellipsis; white-space: var(--one-line); }
  .live-tag { font-size: var(--fs-sm); font-weight: 600; color: var(--c-text); }
  @media (pointer: coarse) {
    .cur { height: var(--h-touch); }
    .pop { gap: 8px; }
  }
  .empty { margin: 0; padding: 10px 12px; color: var(--c-muted); font-size: var(--fs-sm); }
  @media (max-width: 37.5em) {
    .cur { max-width: 170px; padding: 0 9px; }
    .cur .p { overflow: hidden; text-overflow: ellipsis; white-space: var(--one-line); }
    .pop { position: fixed; top: auto; right: var(--s-4); left: var(--s-4); min-width: 0; max-width: none; max-height: 70dvh; overflow: auto; }
  }
  :global(html[data-text='large']) .cur { height: auto; min-height: var(--h-sm); white-space: normal; text-align: left; }
  :global(html[data-text='large']) .p { min-width: 5ch; }
</style>
