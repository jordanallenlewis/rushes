<script lang="ts">
  // Settings, Account: who is signed in to the site for shared styles, what this Rushes may do in that name, and the way
  // out. Nothing in the editor needs an account. Opening this part asks the site once whether the sign-in still counts.
  import { onMount, tick, untrack } from 'svelte';
  import { hub } from '../lib/hub.svelte';
  import { when } from '../lib/styleWords';
  import AccountMark from './AccountMark.svelte';
  import Icon from './Icon.svelte';
  import SignedOutHere from './styles/SignedOutHere.svelte';
  import SignIn from './styles/SignIn.svelte';
  import ToAccount from './styles/ToAccount.svelte';

  let box = $state<HTMLElement>(); let leaving = $state(false); let ready = $state(false);
  const about = $derived(hub.about);
  const line = $derived(about === 'offline' ? `${hub.site} cannot be reached right now. This is what this computer remembers.` : about && about.since ? `Signed in on this computer. Your account is from ${when(about.since)}.` : 'Signed in on this computer.');
  const stop = $derived.by(() => {
    const no = about && about !== 'offline' ? about.why_not : null;
    if (no?.code === 'muted') return 'You cannot publish, rate or comment right now. The reason is on your account page.';
    return no?.message || `${hub.site} takes nothing new from you right now. Your account page can say why.`;
  });
  onMount(async () => { await hub.load(); ready = true; });
  $effect(() => { if (ready && hub.handle) untrack(() => void hub.look()); }); // now, and after a sign-in here
  async function out() {
    leaving = true;
    await hub.signOut();
    leaving = false;
    await tick();
    box?.querySelector<HTMLElement>('.btn')?.focus(); // the pressed button is gone
  }
</script>

<div class="account" bind:this={box} data-testid="account">
  {#if !hub.state}
    {#if ready}<p class="lede">Rushes could not read the account. <button class="btn" onclick={() => hub.load()}>Try again</button></p>{:else}<div class="skeleton" aria-busy="true"></div>{/if}
  {:else if hub.elsewhere}
    <p class="lede">{hub.elsewhereWhy}</p>
  {:else}
    <SignedOutHere />
    {#if hub.handle}
      <div class="who">
        <AccountMark handle={hub.handle} size={40} />
        <div><p class="name">{hub.handle}</p><p class="dim" role="status">{line}</p></div>
      </div>
      {#if about && about !== 'offline' && !about.may_write}<p class="note"><Icon name="warn" size={14} /><span>{stop}</span>{#if about.why_not?.code !== 'read_only'}<ToAccount />{/if}</p>{/if}
      <div class="set-rows">
        <div class="set-row">
          <div class="set-what"><span>What this computer may do</span><small>Publish and withdraw your styles, rate, comment and report, as {hub.handle}, each time you confirm it.</small><small>This sign-in is only for shared styles on {hub.site}. Rushes cannot see your e-mail address or change your account.</small></div>
        </div>
        {#if hub.accountPage}
          <div class="set-row">
            <div class="set-what"><span>Your account on {hub.site}</span><small>Your styles, and the apps that are signed in. Opens in the browser.</small></div>
            <a class="btn" href={hub.accountPage} target="_blank" rel="noopener noreferrer">Open account<Icon name="external" size={14} /></a>
          </div>
        {/if}
        <div class="set-row">
          <div class="set-what"><span>Sign out on this computer</span><small>{about === 'offline' ? `${hub.site} cannot be told right now. Rushes tells it the next time.` : `Ends the sign-in here and on ${hub.site}.`} Your profiles and videos stay.</small></div>
          <button class="btn" disabled={leaving} onclick={out}>{leaving ? 'Signing out…' : 'Sign out'}</button>
        </div>
      </div>
    {:else if !hub.state.enabled}
      <p class="lede">Shared styles are switched off, and an account is only for them. Rushes does not contact the site while they are off.</p>
      {#if hub.state.address}<button class="btn lg" onclick={() => hub.turn(true)}>Switch on</button>{/if}
    {:else}
      <SignIn plain why="With an account you can share your styles, and rate and comment on other people's. Everything else in Rushes works without one." />
    {/if}
  {/if}
</div>

<style>
  .account { display: grid; grid-template-columns: minmax(0, 1fr); justify-items: start; gap: var(--s-6); }
  .account > :global(*) { justify-self: stretch; }
  .account > .btn { justify-self: start; }
  .lede { color: var(--c-muted); }
  .who { display: flex; align-items: center; gap: var(--s-5); min-width: 0; }
  .who > div { min-width: 0; }
  .name { font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); overflow-wrap: anywhere; user-select: text; }
  .dim { color: var(--c-muted); }
  .note { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); padding: var(--s-4) var(--s-5); border-radius: var(--r-md); background: var(--c-raised); }
  .note :global(svg) { flex: none; } .note span { flex: 1 1 240px; }
  .set-row { padding: var(--s-4) 0; }
  .skeleton { height: 120px; }
</style>
