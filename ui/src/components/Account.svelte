<script lang="ts">
  import { onMount, tick, untrack } from 'svelte';
  import { styleHref } from '../lib/app.svelte';
  import { hub } from '../lib/hub.svelte';
  import { styleName, when } from '../lib/styleWords';
  import AccountMark from './AccountMark.svelte';
  import Icon from './Icon.svelte';
  import SignedOutHere from './styles/SignedOutHere.svelte';
  import SignIn from './styles/SignIn.svelte';
  import ToAccount from './styles/ToAccount.svelte';

  let box = $state<HTMLElement>(); let leaving = $state(false); let changing = $state(false); let ready = $state(false);
  const about = $derived(hub.about);
  const recent = $derived(hub.webSaves && hub.libraryKind === 'saved' && !hub.library?.offline ? hub.library?.styles[0] : null);
  const temporary = $derived(hub.state?.legacy ? 'This session only. The site may still list this computer after you quit.' : 'This session only. Up to one hour.');
  const line = $derived(about === 'offline' ? `${hub.site} cannot be reached right now. This is what this computer remembers.` : about && about.since ? `Signed in on this computer. Your account is from ${when(about.since)}.` : 'Signed in on this computer.');
  const stop = $derived.by(() => {
    const no = about && about !== 'offline' ? about.why_not : null;
    if (no?.code === 'muted') return 'You cannot publish, rate or comment right now. The reason is on your account page.';
    return no?.message || `${hub.site} takes nothing new from you right now. Your account page can say why.`;
  });
  onMount(async () => { await hub.load(); ready = true; });
  const connected = $derived(hub.connection);
  $effect(() => { if (ready && connected) untrack(() => void hub.look()); }); // now, and after a sign-in here
  async function picture() {
    changing = true;
    await hub.changeLibrary({ picture: !hub.state?.picture_on });
    changing = false;
  }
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
    {#if hub.signedIn}
      <div class="who">
        <AccountMark size={44} />
        <div>
          <p class="name">{hub.state.maker || hub.label}{#if hub.state.maker}<span class="dim"> {hub.label}</span>{/if}</p>
          <p class="dim" role="status">{hub.state.session_only ? temporary : line}</p>
        </div>
      </div>
      {#if about && about !== 'offline' && about.may_write === false && hub.handle}
        <p class="note"><Icon name="warn" size={14} /><span>{stop}</span>{#if about.why_not?.code !== 'read_only'}<ToAccount />{/if}</p>
      {/if}
      <div class="set-rows airy">
        {#if hub.state.enabled}
          <div class="set-row">
            <div class="set-what"><span>Website saves · {hub.webSaves ? 'On' : 'Off'}</span>
              {#if hub.state.legacy}
                <small>This sign-in only supports sharing. If the site offers website saves, sign out and sign in again to allow them.</small>
              {:else if recent}
                <small>Saved on the website · <a href={styleHref(recent.id)}>{styleName(recent.name)}</a></small>
              {:else}<small>{hub.webSaves ? 'Read saved tastes in your library. Local saves stay here.' : 'Allow this computer to read website saves in Connected apps.'}</small>{/if}
            </div>
            {#if hub.webSaves}
              <a class="btn" href="#/styles/saved">Saved tastes</a>
              {#if hub.savedPage}<a class="btn" aria-label="Manage website saves" href={hub.savedPage} target="_blank" rel="noopener noreferrer">Manage<Icon name="external" size={14} /></a>{/if}
            {/if}
            {#if !hub.state.legacy}<button class="btn" disabled={changing} onclick={() => hub.look()}>Refresh</button>{/if}
          </div>
          {#if hub.handle}
            <div class="set-row">
              <div class="set-what"><span id="public-picture">Public picture and name</span><small>Show your maker page picture and name here.</small></div>
              <button class="switch" role="switch" aria-labelledby="public-picture" aria-checked={!!hub.state.picture_on} disabled={changing} onclick={picture}></button>
            </div>
          {/if}
          <div class="set-row">
            <div class="set-what"><span>Sharing</span><small>{hub.handle ? 'You can publish, withdraw, rate, comment and report. You choose each time.' : 'Choose a public name on the website before you post.'}</small></div>
            {#if !hub.handle}<ToAccount />{/if}
          </div>
        {:else}
          <p class="dim">Shared tastes are off. Rushes will only contact the site to sign out.</p>
        {/if}
        {#if hub.appsPage}
          <div class="set-row">
            <div class="set-what"><span>Connected computers</span><small>Manage permissions or sign out another computer on {hub.site}.</small></div>
            <a class="btn" href={hub.appsPage} target="_blank" rel="noopener noreferrer">Connected apps<Icon name="external" size={14} /></a>
          </div>
        {/if}
        <div class="set-row">
          <div class="set-what"><span>This computer</span><small>Signing out keeps your projects and local tastes.</small></div>
          <button class="btn" disabled={leaving} onclick={out}>{leaving ? 'Signing out…' : 'Sign out here'}</button>
        </div>
      </div>
    {:else if !hub.state.enabled}
      <p class="lede">Shared tastes are off. You can still edit offline.</p>
      {#if hub.state.address}<button class="btn lg" onclick={() => hub.turn(true)}>Switch on</button>{/if}
    {:else}
      <SignIn plain why="Sign in to see tastes you saved on the website and share your own." />
      <p class="privacy"><Icon name="lock" size={14} />No account needed to edit, export or browse public tastes.</p>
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
  .privacy { display: flex; align-items: center; gap: var(--s-3); color: var(--c-muted); padding-top: var(--s-6); border-top: 1px solid var(--c-line); }
  .privacy :global(svg) { flex: none; }
  .set-what { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .set-what a { color: var(--c-text); text-decoration: underline; text-underline-offset: 2px; }
  @media (max-width: 719px) { .set-row { flex-wrap: wrap; gap: var(--s-4); } .set-what { flex-basis: 160px; } }
  .skeleton { height: 120px; }
</style>
