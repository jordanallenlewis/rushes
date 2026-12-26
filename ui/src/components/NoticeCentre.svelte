<script lang="ts">
  // The bell and its list: what was said lately, newest first, with what can still be done about it.
  import { tick } from 'svelte';
  import { commands } from '../lib/commands.svelte';
  import { popIn, popOut } from '../lib/motion';
  import { howFar, offers, type Notice } from '../lib/noticeModel';
  import { notices } from '../lib/notices.svelte';
  import { ago } from '../lib/runs';
  import Icon from './Icon.svelte';

  let bell = $state<HTMLButtonElement>();
  let list = $state<HTMLElement>();
  const keys = $derived(commands.shown('notices.open', 'Mod+8'));
  const unread = $derived(notices.unread);

  function close(refocus = true) {
    if (!notices.open) return;
    notices.show(false);
    if (refocus) bell?.focus();
  }
  $effect(() => { if (notices.open) void tick().then(() => list?.focus()); });
  function outside(e: PointerEvent) {
    const t = e.target as Node;
    if (notices.open && !list?.contains(t) && !bell?.contains(t)) close(false);
  }
  function key(e: KeyboardEvent) {
    if (e.key !== 'Escape' || !notices.open) return;
    e.preventDefault(); e.stopPropagation();
    close();
  }
  /** The buttons of a line go with it: the focus stays in the list, or goes with the action. What starts something is seen here. */
  async function use(n: Notice) {
    notices.answer(n.id);
    await tick();
    if (notices.list.find((x) => x.id === n.id)?.weight === 'progress') { if (notices.open) list?.focus(); return; }
    if (list?.contains(document.activeElement) || document.activeElement === document.body) bell?.focus();
    close(false);
  }
  function decline(n: Notice) { notices.dismiss(n.id); void tick().then(() => list?.focus()); }
  function clear() { notices.clear(); void tick().then(() => list?.focus()); }
</script>

<svelte:window onpointerdown={outside} onkeydowncapture={key} />

<div class="wrap">
  <button
    class="btn icon ghost bell" bind:this={bell} data-command="notices.open" aria-haspopup="dialog" aria-expanded={notices.open}
    aria-label="Notices{unread ? `, ${unread} new` : ''}" title="Notices ({keys})" onclick={() => notices.show()}
  ><Icon name="bell" /><i class="new" class:on={unread > 0} aria-hidden="true"></i></button>
  {#if notices.open}
    <div class="list popover" role="dialog" aria-label="Notices" tabindex="-1" bind:this={list} in:popIn out:popOut>
      <div class="head"><h2>Notices</h2>{#if notices.list.some((n) => n.weight !== 'progress')}<button class="btn sm ghost" onclick={clear}>Clear all</button>{/if}</div>
      {#if notices.list.length}
        <ul>
          {#each notices.list as n (n.id)}
            {@const far = n.progress ? howFar(n.progress) : null}
            <li class={n.tone}>
              <i class="dot" aria-hidden="true"></i>
              <div class="what">
                {#if n.title}<p class="title">{n.title}</p>{/if}
                <p class:sub={!!n.title}>{n.text}{#if n.times > 1}{' '}({n.times} times){/if}</p>
                {#if n.fix}<p class="sub">{n.fix}</p>{/if}
                {#if n.progress}<p class="sub num">{[far === null ? '' : `${Math.round(far * 100)} %`, n.progress.text].filter(Boolean).join(' · ')}</p>{/if}
                <p class="when">{ago(n.at / 1000)}</p>
                {#if (n.main && !n.answered) || n.link || (n.later && offers(n))}
                  <div class="acts">
                    {#if n.main && !n.answered}<button class="btn sm" onclick={() => void use(n)}>{n.main.label}</button>{/if}
                    {#if n.later && offers(n)}<button class="btn sm ghost" onclick={() => decline(n)}>{n.later.label}</button>{/if}
                    {#if n.link}<a class="btn sm ghost" href={n.link.href} target="_blank" rel="noopener noreferrer">{n.link.label}</a>{/if}
                  </div>
                {/if}
              </div>
            </li>
          {/each}
        </ul>
      {:else}
        <div class="none"><p>Nothing new.</p><p class="sub">Finished edits, updates and things that need you are kept here until you close Rushes.</p></div>
      {/if}
      <div class="foot"><a href="#/settings/notices" onclick={() => close(false)}>Choose what to show</a></div>
    </div>
  {/if}
</div>

<style>
  .wrap { position: relative; flex: none; }
  .bell { position: relative; }
  .new { position: absolute; top: calc(50% - 12px); right: calc(50% - 12px); width: 8px; height: 8px; border: 2px solid var(--c-surface); border-radius: 50%; background: var(--c-text); box-sizing: content-box; opacity: 0; transform: scale(0.9); transition: opacity var(--m-base) var(--ease), transform var(--m-base) var(--ease); }
  .new.on { opacity: 1; transform: none; }
  .list { position: absolute; z-index: 45; top: calc(100% + var(--s-3)); right: 0; display: flex; flex-direction: column; width: 360px; max-height: min(70vh, 560px); transform-origin: top right; animation: none; outline: none; }
  .head { flex: none; display: flex; align-items: center; justify-content: space-between; min-height: var(--h-touch); padding: 0 var(--s-4) 0 var(--s-6); }
  h2 { font-size: var(--fs-md); line-height: var(--lh-md); font-weight: 600; }
  ul { flex: 1; min-height: 0; margin: 0; padding: 0; overflow-y: auto; list-style: none; }
  li { display: flex; gap: var(--s-4); padding: var(--s-4) var(--s-6); border-top: 1px solid var(--c-line); }
  .dot { margin-top: 5px; background: transparent; }
  .ok .dot { background: var(--c-success); }
  .error .dot { background: var(--c-danger); }
  .info .dot { background: var(--c-faint); }
  .what { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .title { font-weight: 600; }
  .sub { color: var(--c-muted); }
  .when { margin-top: var(--s-1); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .num { font-variant-numeric: tabular-nums; }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-3); margin: var(--s-3) 0 var(--s-1); }
  .acts a { text-decoration: none; }
  .none { padding: var(--s-5) var(--s-6) var(--s-7); border-top: 1px solid var(--c-line); }
  .none .sub { margin-top: var(--s-1); text-wrap: pretty; }
  .foot { flex: none; display: flex; align-items: center; min-height: var(--h-touch); padding: 0 var(--s-6); border-top: 1px solid var(--c-line); font-size: var(--fs-sm); }
  .foot a { display: inline-flex; align-items: center; min-height: var(--h-touch); color: var(--c-muted); text-underline-offset: 3px; }
  .foot a:hover { color: var(--c-text); }
  @media (max-width: 600px) { .list { position: fixed; top: calc(var(--h-touch) + var(--s-6) + env(safe-area-inset-top)); right: var(--s-4); left: var(--s-4); width: auto; } }
</style>
