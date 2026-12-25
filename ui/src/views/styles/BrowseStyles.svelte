<script lang="ts">
  import { onMount } from 'svelte';
  import { app, styleHref } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import { takeName } from '../../lib/projects';
  import { shell } from '../../lib/shell.svelte';
  import { KINDS, PACES, SCREENS, SORTS, sayCopy, sayOldList, styleOfLink, trouble, type Trouble } from '../../lib/styleWords';
  import type { StyleCard } from '../../lib/types';
  import EmptyState from '../../components/EmptyState.svelte';
  import Icon from '../../components/Icon.svelte';
  import ProjectMenu from '../../components/ProjectMenu.svelte';
  import Toolbar from '../../components/Toolbar.svelte';
  import FirstStyle from '../../components/styles/FirstStyle.svelte';
  import HubTrouble from '../../components/styles/HubTrouble.svelte';
  import SignedOutHere from '../../components/styles/SignedOutHere.svelte';
  import SignIn from '../../components/styles/SignIn.svelte';
  import StyleTile from '../../components/styles/StyleTile.svelte';
  let { person = '', saved = false }: { person?: string; saved?: boolean } = $props();

  let pane = $state<HTMLElement>(); let asking = $state(false); let typing: ReturnType<typeof setTimeout> | undefined;
  let theirs = $state.raw<StyleCard[] | null>(null); let theirPage = $state(1); let theirMore = $state(false); let theirCopy = $state<string | null>(null); let theirWhy = $state(''); let theirOld = $state<string | null>(null); let theirTrouble = $state.raw<Trouble | null>(null);
  const list = $derived(saved ? hub.saved : person ? theirs : hub.styles); const wrong = $derived(saved ? null : person ? theirTrouble : hub.trouble);
  const more = $derived(!saved && (person ? theirMore : hub.more)); const copy = $derived(saved ? null : person ? theirCopy : hub.copyOf);
  const old = $derived(saved ? null : person ? theirOld : hub.listOld);
  /** The list of everybody's styles: the one that is searched and sorted. */
  const all = $derived(!person && !saved);
  const forName = $derived.by(() => { const t = shell.takes.find((x) => x.take === hub.forTake); return t ? takeName(t) : hub.forTake; });
  /** Nothing is shared at all: there is nothing to search, so the page is an invitation. */
  const nobody = $derived(all && !!list && !list.length && !hub.filtered && !copy && !hub.loading);
  const mine = $derived(!!person && person === hub.handle);
  /** While there are only a few, the last place in the list asks for one more. */
  const invite = $derived(!!list && list.length > 0 && list.length < 9 && !more && !copy && !saved && (person ? mine : !hub.filtered));
  const title = $derived(saved ? 'Saved styles' : person ? `Styles of ${person}` : 'Find a style');
  $effect(() => { document.title = `${title} · Rushes`; });

  async function load(next = false) {
    if (saved) return hub.readSaved();
    if (!person) return hub.search(next);
    try { const d = await app.client.stylesBy(person, next ? theirPage + 1 : 1); theirs = next ? [...(theirs ?? []), ...d.styles] : d.styles; theirPage = d.page; theirMore = d.more; theirCopy = d.copy_of; theirWhy = d.copy_because ?? ''; theirOld = d.list_old ?? null; theirTrouble = null; } catch (e) { theirTrouble = trouble(e); }
  }
  onMount(() => {
    if (saved || !hub.saved) void hub.readSaved();
    if (saved) return;
    if (person) { void load(); return; }
    if (!hub.styles || hub.copyOf) void hub.search(); else requestAnimationFrame(() => pane?.scrollTo({ top: hub.scroll }));
    return () => clearTimeout(typing);
  });
  /** Somebody may put the link of a style in here. It opens that style's page, like a link would, and nothing more. */
  function type(v: string) {
    const linked = styleOfLink(v, hub.state?.address ?? '');
    if (linked) { clearTimeout(typing); if (hub.q) { hub.q = ''; void hub.search(); } app.go({ view: 'styles', section: linked }); return; }
    hub.q = v; clearTimeout(typing); typing = setTimeout(() => void hub.search(), 250);
  }
  function find(e: SubmitEvent) { e.preventDefault(); clearTimeout(typing); void hub.search(); }
  $effect(() => { if (hub.handle) asking = false; });
  const menu = $derived([
    ...hub.accountMenu(() => (asking = true)),
    ...(hub.handle && person !== hub.handle ? [{ label: 'Styles you share', icon: 'profile', run: () => app.go({ view: 'styles', section: `@${hub.handle}` }) }] : []),
    ...(hub.elsewhere ? [] : [{ label: 'Switch shared styles off', icon: 'eye-off', run: () => void hub.turn(false) }]),
  ]);
  const reachable = $derived(!wrong || wrong.kind === 'other' || wrong.kind === 'busy');
</script>

<Toolbar crumbs={person || saved ? [{ label: 'Your styles', href: '#/profiles' }, { label: 'Find a style', href: '#/styles' }, { label: person || 'Saved' }] : [{ label: 'Your styles', href: '#/profiles' }, { label: 'Find a style' }]}>
  {#snippet trailing()}{#if reachable && menu.length}<ProjectMenu label="More: sign in, switch off" items={menu} down />{/if}{/snippet}
</Toolbar>

<main class="find" bind:this={pane} onscroll={() => { if (all && pane) hub.scroll = pane.scrollTop; }}>
  <div class="wrap">
    <header>
      <div><h1>{title}</h1>{#if hub.forTake}<p>For your project {forName}. <a href="#/new/{encodeURIComponent(hub.forTake)}">Back to it</a></p>{:else if saved}<p>Only you see this list. It is kept on this computer.</p>{:else if all && !wrong}<p>{nobody ? 'Styles that people share, for you to use and change.' : 'Made by other people, shown on a short sample.'}</p>{/if}</div>
      {#if all && !wrong && !nobody}
        <form role="search" onsubmit={find}><Icon name="search" size={14} /><input class="input" type="search" aria-label="Search styles" placeholder="Search, or paste a link" maxlength="200" autocomplete="off" spellcheck="false" value={hub.q} oninput={(e) => type(e.currentTarget.value)} /></form>
      {/if}
    </header>
    {#if asking && !hub.handle}<SignIn first why="Sign in to rate, comment and share your own styles." />{/if}
    <SignedOutHere />
    {#if !person && !hub.elsewhere}<nav class="seg which" aria-label="Which styles"><a href={styleHref()} aria-current={saved ? undefined : 'page'}>All styles</a><a href={styleHref('saved')} aria-current={saved ? 'page' : undefined}>Saved{#if hub.saved?.length}<span class="n num">{hub.saved.length}</span>{/if}</a></nav>{/if}
    {#if person && wrong?.kind === 'gone'}
      <EmptyState level={2} icon="profile" title={mine ? 'You share no style yet' : `${person} shares no style right now`}><p>{mine ? 'Open a style of yours and choose “Share this style”. You see everything that becomes public before it does.' : 'Styles you got from them keep working.'}</p><div class="acts">{#if mine}<a class="btn" href="#/profiles">Open your styles</a>{:else}<a class="btn" href="#/styles">Find another style</a>{/if}</div></EmptyState>
    {:else if wrong}<HubTrouble trouble={wrong} onagain={() => void load()} />
    {:else}
      {#if all && !nobody}
        <div class="filters">
          <fieldset><legend class="sr-only">Kind of video</legend>{#each KINDS as k (k.id)}<label class:on={hub.kind === k.id}><input type="radio" name="kind" value={k.id} checked={hub.kind === k.id} onchange={() => { hub.kind = k.id; void hub.search(); }} />{k.label}</label>{/each}</fieldset>
          <span class="picks"><select class="input" aria-label="Watched on" value={hub.screen} onchange={(e) => { hub.screen = e.currentTarget.value as typeof hub.screen; void hub.search(); }}>{#each SCREENS as p (p.id)}<option value={p.id}>{p.label}</option>{/each}</select>
            <select class="input" aria-label="Pace" value={hub.pace} onchange={(e) => { hub.pace = e.currentTarget.value; void hub.search(); }}>{#each PACES as p (p.id)}<option value={p.id}>{p.label}</option>{/each}</select>
            <select class="input" aria-label="Order" value={hub.sort} onchange={(e) => { hub.sort = e.currentTarget.value as typeof hub.sort; void hub.search(); }}>{#each SORTS as s (s.id)}<option value={s.id}>{s.label}</option>{/each}</select></span>
        </div>
      {/if}
      {#if copy}<p class="copy" data-testid="copy-of" role="status"><Icon name="cloud" size={14} /><span>{sayCopy(copy, person ? theirWhy : hub.copyBecause)}, without samples.</span><button class="btn sm" onclick={() => void load()}>Try again</button></p>{/if}
      {#if old}<p class="copy" data-testid="list-old" role="status"><Icon name="warn" size={14} /><span>{sayOldList(old)}</span></p>{/if}
      {#if !list}<ul class="grid" aria-busy="true" aria-label="Loading styles">{#each [1, 2, 3, 4, 5, 6] as n (n)}<li class="ghost"><div class="skeleton pic"></div><div class="skeleton l1"></div><div class="skeleton l2"></div></li>{/each}</ul>
      {:else if list.length}
        <ul class="grid" aria-label="Styles" aria-busy={all && hub.loading} data-testid="style-list">{#each list as s (s.id)}<StyleTile style={s} />{/each}
          {#if invite}<li class="invite"><a href="#/profiles"><span class="pic"><Icon name="plus" size={20} /></span><b>Share one of yours</b><span>Any style you made can be shared.</span></a></li>{/if}</ul>
        {#if more}<div class="next"><button class="btn lg" disabled={hub.loading} onclick={() => void load(true)}>{hub.loading ? 'Loading…' : 'Show more'}</button></div>{/if}
      {:else if saved}
        <EmptyState level={2} icon="bookmark" title="Nothing saved yet"><p>Save a style on its page or its picture, and you find it here again, also without the internet.</p><div class="acts"><a class="btn" href={styleHref()}>Look at all styles</a></div></EmptyState>
      {:else if hub.filtered && all}
        <EmptyState level={2} icon="search" title={more ? 'None so far' : 'No style fits'}><p>{more ? 'The first styles do not fit. There are more to look through.' : 'Try another word, or look at all of them.'}</p><div class="acts">{#if more}<button class="btn" disabled={hub.loading} onclick={() => void load(true)}>{hub.loading ? 'Looking…' : 'Look further'}</button>{/if}<button class="btn" onclick={() => hub.clear()}>Show all styles</button></div></EmptyState>
      {:else}
        {#if nobody}<FirstStyle />{:else}<EmptyState level={2} icon="profile" title="No styles here"><p>There is nothing to show right now.</p><div class="acts"><button class="btn" onclick={() => void load()}>Try again</button></div></EmptyState>{/if}
      {/if}
      <p class="sr-only" role="status">{list && !hub.loading ? `${list.length} style${list.length === 1 ? '' : 's'} shown${more ? ', more below' : ''}` : ''}</p>
    {/if}
  </div>
</main>

<style>
  .find { flex: 1; min-height: 0; overflow: auto; padding: var(--s-9) var(--s-9) var(--s-11); }
  .wrap { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-7); max-width: 1280px; margin: 0 auto; }
  header { display: flex; align-items: end; justify-content: space-between; flex-wrap: wrap; gap: var(--s-6); }
  header > div { min-width: 0; }
  h1 { font-size: var(--fs-xl); line-height: var(--lh-xl); font-weight: var(--fw-xl); overflow-wrap: anywhere; }
  header p { margin-top: var(--s-2); color: var(--c-muted); overflow-wrap: anywhere; }
  header p a { color: var(--c-text); }
  form { position: relative; flex: 0 1 280px; }
  form :global(svg) { position: absolute; top: 50%; left: var(--s-4); translate: 0 -50%; color: var(--c-faint); pointer-events: none; }
  form .input { width: 100%; padding-left: var(--s-9); }
  .filters { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--s-5); }
  fieldset { display: flex; flex-wrap: wrap; gap: var(--s-2); min-width: 0; margin: 0 0 0 calc(var(--s-5) * -1); padding: 0; border: 0; }
  fieldset label { position: relative; display: inline-flex; align-items: center; height: var(--h-md); padding: 0 var(--s-5); border-radius: var(--r-sm); color: var(--c-muted); font-weight: 500; cursor: pointer; }
  fieldset label:hover { color: var(--c-text); }
  fieldset label.on { background: var(--c-hover); color: var(--c-text); }
  fieldset label:has(:focus-visible) { outline: 2px solid var(--c-focus); outline-offset: 2px; }
  fieldset input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; cursor: pointer; }
  .picks { display: flex; gap: var(--s-4); }
  .copy { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); padding: var(--s-4) var(--s-5); border-radius: var(--r-md); background: var(--c-raised); }
  .copy > span { flex: 1; min-width: 200px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(300px, 100%), 1fr)); gap: var(--s-9) var(--s-7); margin: 0; padding: 0; list-style: none; transition: opacity var(--m-fast) linear; }
  .grid[aria-busy='true'] { opacity: 0.6; }
  .invite a { display: grid; gap: var(--s-2); color: var(--c-muted); text-decoration: none; }
  .invite .pic { display: grid; place-items: center; margin-bottom: var(--s-3); border: 1px dashed var(--c-line-strong); transition: background-color var(--m-fast) var(--ease), color var(--m-fast) var(--ease); }
  .invite a:hover .pic { background: var(--c-hover); color: var(--c-text); }
  .invite b { color: var(--c-text); font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  @media (max-width: 600px) { .invite .pic { aspect-ratio: 5 / 1; } }
  .invite a:focus-visible { outline-offset: 4px; border-radius: var(--r-md); }
  .ghost { display: grid; gap: var(--s-4); }
  .pic { aspect-ratio: 16 / 9; border-radius: var(--r-md); }
  .l1 { width: 45%; height: 16px; } .l2 { width: 75%; height: 12px; }
  .which { justify-self: start; } .which .n { margin-left: var(--s-3); color: var(--c-muted); }
  .next, .acts { display: flex; justify-content: center; gap: var(--s-4); }
  .acts { margin-top: var(--s-6); }
  @media (max-width: 600px) {
    .find { padding: var(--s-7) var(--s-6) var(--s-10); }
    form { flex: 1 0 100%; }
    fieldset { flex-wrap: nowrap; overflow-x: auto; margin: 0 calc(var(--s-6) * -1); padding: var(--s-2) var(--s-6); scrollbar-width: none; }
    fieldset label { flex: none; }
    .filters { display: grid; grid-template-columns: minmax(0, 1fr); }
    .picks > select { flex: 1; }
  }
  @media (pointer: coarse) { fieldset label { height: var(--h-touch); } fieldset { gap: var(--s-4); } }
</style>
