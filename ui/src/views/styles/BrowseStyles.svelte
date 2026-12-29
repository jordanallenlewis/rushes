<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { app, styleHref } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import { takeName } from '../../lib/projects';
  import { reducedMotion } from '../../lib/motion';
  import { scrollHint } from '../../lib/scrollHint';
  import { shell } from '../../lib/shell.svelte';
  import { KINDS, PACES, SCREENS, SORTS, sayCopy, sayOldList, styleOfLink, trouble, when, type Trouble } from '../../lib/styleWords';
  import type { StyleCard, StyleKind, StyleShelf } from '../../lib/types';
  import EmptyState from '../../components/EmptyState.svelte';
  import Icon from '../../components/Icon.svelte';
  import ProjectMenu from '../../components/ProjectMenu.svelte';
  import Toolbar from '../../components/Toolbar.svelte';
  import FirstStyle from '../../components/styles/FirstStyle.svelte';
  import HubTrouble from '../../components/styles/HubTrouble.svelte';
  import SignedOutHere from '../../components/styles/SignedOutHere.svelte';
  import SignIn from '../../components/styles/SignIn.svelte';
  import StyleTile from '../../components/styles/StyleTile.svelte';
  /** So many styles fit into two rows: fewer are shown as one list. */
  const FEW = 6;
  let { person = '', saved = false }: { person?: string; saved?: boolean } = $props();

  let pane = $state<HTMLElement>(); let asking = $state(false); let typing: ReturnType<typeof setTimeout> | undefined;
  let theirs = $state.raw<StyleCard[] | null>(null); let theirPage = $state(1); let theirMore = $state(false); let theirCopy = $state<string | null>(null); let theirWhy = $state(''); let theirOld = $state<string | null>(null); let theirTrouble = $state.raw<Trouble | null>(null);
  let dismissed = $state(false);
  const web = $derived(hub.webSaves && hub.libraryKind === 'saved' ? hub.library : null);
  const siteIds = $derived(new Set(web?.styles.map((s) => s.id)));
  const bookmarks = $derived(hub.saved && [...hub.saved.filter((s) => !siteIds.has(s.id)), ...(web?.styles ?? [])]);
  const viewer = $derived(saved && hub.webSaves ? hub.connection : '');
  $effect(() => {
    if (viewer) untrack(() => void hub.readLibrary('saved'));
  });
  const list = $derived(saved ? bookmarks : person ? theirs : hub.styles); const wrong = $derived(saved ? null : person ? theirTrouble : hub.trouble);
  const more = $derived(!saved && (person ? theirMore : hub.more)); const copy = $derived(saved ? null : person ? theirCopy : hub.copyOf);
  const old = $derived(saved ? null : person ? theirOld : hub.listOld);
  /** The list of everybody's styles: the one that is searched and sorted. */
  const all = $derived(!person && !saved);
  const forName = $derived.by(() => { const t = shell.takes.find((x) => x.take === hub.forTake); return t ? takeName(t) : hub.forTake; });
  /** Nothing is shared at all: there is nothing to search, so the page is an invitation. */
  const nobody = $derived(all && !!list && !list.length && !hub.filtered && !copy && !hub.loading);
  /** Before somebody looks for anything: a shelf for what the people who run the site picked, and for each kind of video. With a handful of styles in all there is nothing to sort. */
  const shelves = $derived.by<StyleShelf[]>(() => {
    if (!all || !hub.asFound || !list) return [];
    const some = hub.shelves.filter((s) => s.styles.length);
    return some.some((s) => s.id === 'featured') || (some.length > 1 && list.length >= FEW) ? some : [];
  });
  const shelved = $derived(new Set(shelves.flatMap((s) => s.styles.map((c) => c.id))));
  /** What stands on no shelf: the rest of the list, below them. */
  const rest = $derived(shelved.size ? (list ?? []).filter((s) => !shelved.has(s.id)) : list ?? []);
  const TITLES: Record<StyleShelf['id'], string> = { featured: 'Picked by the site', camera: 'You on camera', screen: 'Screen recordings', narrated: 'Voice over pictures', vertical: 'Shorts' };
  async function only(kind: StyleKind) { hub.kind = kind; hub.scroll = 0; pane?.scrollTo({ top: 0 }); await hub.search(); document.querySelector<HTMLElement>('input[name=kind]:checked')?.focus(); }
  let kinds = $state<HTMLElement>(); let further = $state(false);
  // the kind that is chosen is on screen, also on a narrow one
  $effect(() => { void hub.kind; const on = kinds?.querySelector<HTMLElement>('label.on'); if (kinds && on && kinds.scrollWidth > kinds.clientWidth) kinds.scrollTo({ left: on.offsetLeft - (kinds.clientWidth - on.offsetWidth) / 2 }); });
  const mine = $derived(!!person && person === hub.handle);
  /** While there are only a few, the last place in the list asks for one more. */
  const invite = $derived(!!list && list.length > 0 && list.length < 9 && !more && !copy && !saved && (person ? mine : !hub.filtered));
  const title = $derived(saved ? 'Saved tastes' : person ? `Tastes of ${person}` : 'Browse tastes');
  $effect(() => { document.title = `${title} · Rushes`; });

  async function load(next = false) {
    if (saved) return hub.readSaved();
    if (!person) return hub.search(next);
    try { const d = await app.client.stylesBy(person, next ? theirPage + 1 : 1); const known = new Set(next ? theirs?.map((s) => s.id) : []); theirs = next ? [...(theirs ?? []), ...d.styles.filter((s) => !known.has(s.id))] : d.styles; theirPage = d.page; theirMore = d.more && d.page < 50; theirCopy = d.copy_of; theirWhy = d.copy_because ?? ''; theirOld = d.list_old ?? null; theirTrouble = null; } catch (e) { if (next) app.toast('error', trouble(e).title, trouble(e).text); else theirTrouble = trouble(e); }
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
  function openSignIn() {
    if (!saved) { asking = true; return; }
    dismissed = false;
    requestAnimationFrame(() => pane?.querySelector<HTMLElement>('[aria-label="Sign in"] .go')?.focus());
  }
  $effect(() => { if (hub.signedIn) asking = false; });
  const menu = $derived([
    ...hub.accountMenu(openSignIn),
    ...(hub.handle && person !== hub.handle ? [{ label: 'Tastes you share', icon: 'profile', run: () => app.go({ view: 'styles', section: `@${hub.handle}` }) }] : []),
    ...(hub.elsewhere ? [] : [{ label: 'Switch shared tastes off', icon: 'eye-off', run: () => void hub.turn(false) }]),
  ]);
  const reachable = $derived(!wrong || wrong.kind === 'other' || wrong.kind === 'busy');
</script>

<Toolbar crumbs={person || saved ? [{ label: 'Taste Library', href: '#/profiles' }, { label: 'Browse tastes', href: '#/styles' }, { label: person || 'Saved' }] : [{ label: 'Taste Library', href: '#/profiles' }, { label: 'Browse tastes' }]}>
  {#snippet trailing()}{#if reachable && menu.length}<ProjectMenu label="More: sign in, switch off" items={menu} down />{/if}{/snippet}
</Toolbar>

<main class="find" bind:this={pane} onscroll={() => { if (all && pane) hub.scroll = pane.scrollTop; }}>
  <div class="wrap">
    <header>
      <div><h1>{title}</h1>{#if hub.forTake}<p>For your project {forName}. <a href="#/new/{encodeURIComponent(hub.forTake)}">Back to it</a></p>{:else if saved}<p>Local saves stay on this computer.</p>{:else if all && !wrong}<p>{nobody ? 'Tastes that people share, for you to use and change.' : 'Made by other people, for you to try on your own video.'}</p>{/if}</div>
      {#if all && !wrong && !nobody}
        <form role="search" onsubmit={find}><Icon name="search" size={14} /><input class="input" type="search" aria-label="Search tastes" placeholder="Search, or paste a link" maxlength="200" autocomplete="off" spellcheck="false" value={hub.q} oninput={(e) => type(e.currentTarget.value)} /></form>
      {/if}
    </header>
    {#if asking && !hub.signedIn}<SignIn first why="Sign in to rate, comment and share your own tastes." />{/if}
    <SignedOutHere />
    {#if !person}
      <div class="library">
        <nav class="seg which" aria-label="Taste Library">
          <a href="#/profiles/mine:">Mine</a>
          <a href="#/profiles">Built in</a>
          {#if !hub.elsewhere}<a href={styleHref('saved')} aria-current={saved ? 'page' : undefined}>Saved</a>{/if}
          <a href={styleHref()} aria-current={saved ? undefined : 'page'}>Browse</a>
        </nav>
        {#if saved && hub.signedIn}
          <div class="tools">
            {#if hub.savedPage && hub.state?.enabled}<a class="btn ghost" href={hub.savedPage} target="_blank" rel="noopener noreferrer">Manage website saves<Icon name="external" size={14} /></a>{/if}
            {#if hub.webSaves}
              {#if hub.state?.enabled}<button class="btn" onclick={() => hub.readLibrary('saved')} disabled={hub.fetching}><Icon name="rerun" size={14} />Refresh</button>{/if}
              {#if web?.as_of}<button class="btn" onclick={() => hub.changeLibrary({ clear: true })}>Clear downloaded list</button>{/if}
            {/if}
          </div>
        {/if}
      </div>
    {/if}
    {#if saved}
      {#if !hub.signedIn && hub.state?.enabled && !dismissed}
        <SignIn why="Bring over tastes you saved on the website." dismiss={() => (dismissed = true)} />
      {:else if hub.signedIn && !hub.webSaves && hub.state?.enabled}
        <p class="copy">Website saves are off on this computer. <a href="#/settings/account">Account settings</a></p>
      {:else if hub.libraryError}<p class="copy" role="alert">{hub.libraryError}</p>
      {:else if web?.offline && web.as_of}<p class="copy" role="status">Offline. Website saves from {when(web.as_of)}.</p>
      {:else if hub.fetching}<p role="status">Checking website saves…</p>{/if}
    {/if}
    {#if person && wrong?.kind === 'gone'}
      <EmptyState level={2} icon="profile" title={mine ? 'You share no taste yet' : `${person} shares no taste right now`}><p>{mine ? 'Open a taste of yours and choose “Share taste”. You see everything that becomes public before it does.' : 'Tastes you got from them keep working.'}</p><div class="acts">{#if mine}<a class="btn" href="#/profiles">Open your tastes</a>{:else}<a class="btn" href="#/styles">Find another taste</a>{/if}</div></EmptyState>
    {:else if wrong}<HubTrouble trouble={wrong} onagain={() => void load()} />
    {:else}
      {#if all && !nobody}
        <div class="filters">
          <div class="kinds"><fieldset bind:this={kinds} use:scrollHint={(at) => (further = at.right)}><legend class="sr-only">Kind of video</legend>{#each KINDS as k (k.id)}<label class:on={hub.kind === k.id}><input type="radio" name="kind" value={k.id} checked={hub.kind === k.id} onchange={() => { hub.kind = k.id; void hub.search(); }} />{k.label}</label>{/each}</fieldset>
            <!-- a finger or a mouse goes on with it; the keyboard goes from one kind to the next -->
            {#if further}<button class="further" type="button" tabindex="-1" aria-hidden="true" onclick={() => kinds?.scrollBy({ left: kinds.clientWidth * 0.7, behavior: reducedMotion() ? 'auto' : 'smooth' })}><Icon name="chevron-right" size={16} /></button>{/if}</div>
          <span class="picks"><select class="input" aria-label="Watched on" value={hub.screen} onchange={(e) => { hub.screen = e.currentTarget.value as typeof hub.screen; void hub.search(); }}>{#each SCREENS as p (p.id)}<option value={p.id}>{p.label}</option>{/each}</select>
            <select class="input" aria-label="Pace" value={hub.pace} onchange={(e) => { hub.pace = e.currentTarget.value; void hub.search(); }}>{#each PACES as p (p.id)}<option value={p.id}>{p.label}</option>{/each}</select>
            <select class="input" aria-label="Order" value={hub.sort} onchange={(e) => { hub.sort = e.currentTarget.value as typeof hub.sort; void hub.search(); }}>{#each SORTS as s (s.id)}<option value={s.id}>{s.label}</option>{/each}</select></span>
        </div>
      {/if}
      {#if copy}<p class="copy" data-testid="copy-of" role="status"><Icon name="cloud" size={14} /><span>{sayCopy(copy, person ? theirWhy : hub.copyBecause)}, without samples.</span><button class="btn sm" onclick={() => void load()}>Try again</button></p>{/if}
      {#if old}<p class="copy" data-testid="list-old" role="status"><Icon name="warn" size={14} /><span>{sayOldList(old)}</span></p>{/if}
      {#if !list}<ul class="grid" aria-busy="true" aria-label="Loading tastes">{#each [1, 2, 3, 4, 5, 6] as n (n)}<li class="ghost"><div class="skeleton pic"></div><div class="skeleton l1"></div><div class="skeleton l2"></div></li>{/each}</ul>
      {:else if list.length}
        {#if shelves.length}<div class="shelves">{#each shelves as s (s.id)}
          <section class="shelf" style:--n={Math.min(4, s.styles.length)} aria-labelledby="shelf-{s.id}" data-shelf={s.id} aria-busy={hub.loading}>
            <div class="top"><h2 id="shelf-{s.id}">{TITLES[s.id]}</h2>{#if s.more && s.id !== 'featured'}{@const kind = s.id}<button class="btn sm ghost" aria-label="All tastes: {TITLES[s.id]}" onclick={() => void only(kind)}>See all</button>{/if}</div>
            <ul use:scrollHint aria-label={TITLES[s.id]}>{#each s.styles as c (c.id)}<StyleTile style={c} />{/each}</ul>
          </section>
        {/each}</div>{/if}
        {#if shelves.length && rest.length}<h2 class="other" id="other-styles">More tastes</h2>{/if}
        {#if rest.length || invite}<ul class="grid" class:four={shelves.length} aria-label="Tastes" aria-busy={all && hub.loading} data-testid="style-list">{#each rest as s (s.id)}<StyleTile style={s} {saved} website={siteIds.has(s.id)} />{/each}
          {#if invite}<li class="invite"><a href="#/profiles"><span class="pic"><Icon name="plus" size={20} /></span><b>Share one of yours</b><span>Any taste you made can be shared.</span></a></li>{/if}</ul>{/if}
        {#if more}<div class="next"><button class="btn lg" disabled={hub.loading} onclick={() => void load(true)}>{hub.loading ? 'Loading…' : 'Show more'}</button></div>{/if}
      {:else if saved}
        <EmptyState level={2} icon="bookmark" title="Nothing saved yet"><p>Save a taste on its page or its picture, and you find it here again, also without the internet.</p><div class="acts"><a class="btn" href={styleHref()}>Look at all tastes</a></div></EmptyState>
      {:else if hub.filtered && all}
        <EmptyState level={2} icon="search" title={more ? 'None so far' : 'No taste fits'}><p>{more ? 'The first tastes do not fit. There are more to look through.' : 'Try another word, or look at all of them.'}</p><div class="acts">{#if more}<button class="btn" disabled={hub.loading} onclick={() => void load(true)}>{hub.loading ? 'Looking…' : 'Look further'}</button>{/if}<button class="btn" onclick={() => hub.clear()}>Show all tastes</button></div></EmptyState>
      {:else}
        {#if nobody}<FirstStyle />{:else}<EmptyState level={2} icon="profile" title="No tastes here"><p>There is nothing to show right now.</p><div class="acts"><button class="btn" onclick={() => void load()}>Try again</button></div></EmptyState>{/if}
      {/if}
      <p class="sr-only" role="status">{list && !hub.loading ? `${new Set([...shelved, ...list.map((s) => s.id)]).size} taste${list.length === 1 ? '' : 's'} shown${more ? ', more below' : ''}` : ''}</p>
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
  .shelves { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--s-9) var(--s-7); }
  .shelf { grid-column: 1 / -1; align-content: start; display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-5); min-width: 0; }
  .other { margin-top: var(--s-5); }
  .top { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); }
  h2 { font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  .top { min-height: var(--h-sm); }
  /* one row: four side by side where they fit, else it scrolls, and the next one looks in at the edge */
  .shelf ul { --gap: var(--s-7); display: flex; gap: var(--gap); margin: calc(var(--s-3) * -1); padding: var(--s-3); overflow-x: auto; scroll-snap-type: x proximity; scroll-padding: var(--s-3); scrollbar-width: none; list-style: none; }
  .shelf ul > :global(.tile) { flex: 0 0 max(250px, calc((100% - 3 * var(--gap)) / 4)); scroll-snap-align: start; }
  /* where four stand side by side, small shelves share a row instead of leaving it empty */
  @media (min-width: 1200px) { .shelf { grid-column: span var(--n); } .shelf ul > :global(.tile) { flex-basis: calc((100% - (var(--n) - 1) * var(--gap)) / var(--n)); } }
  .kinds { position: relative; min-width: 0; }
  .further { display: none; }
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
  @media (min-width: 1200px) { .grid.four { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
  .grid[aria-busy='true'] { opacity: 0.6; }
  .invite a { display: grid; gap: var(--s-2); color: var(--c-muted); text-decoration: none; }
  .invite .pic { display: grid; place-items: center; margin-bottom: var(--s-3); border: 1px dashed var(--c-line-strong); transition: background-color var(--m-fast) var(--ease), color var(--m-fast) var(--ease); }
  .invite a:hover .pic { background: var(--c-hover); color: var(--c-text); }
  .invite b { color: var(--c-text); font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  @media (max-width: 600px) { .invite .pic { aspect-ratio: 5 / 1; } }
  .invite a:focus-visible { outline-offset: 4px; border-radius: var(--r-md); }
  .ghost:not(.btn) { display: grid; gap: var(--s-4); }
  .pic { aspect-ratio: 16 / 9; border-radius: var(--r-md); }
  .l1 { width: 45%; height: 16px; } .l2 { width: 75%; height: 12px; }
  .library, .tools, .which { display: flex; align-items: center; gap: var(--s-3); flex-wrap: wrap; }
  .library { justify-content: space-between; }
  .which { height: auto; max-width: 100%; gap: var(--s-1); }
  .next, .acts { display: flex; justify-content: center; gap: var(--s-4); }
  .acts { margin-top: var(--s-6); }
  @media (max-width: 600px) {
    .find { padding: var(--s-7) var(--s-6) var(--s-10); }
    form { flex: 1 0 100%; }
    fieldset { flex-wrap: nowrap; overflow-x: auto; margin: 0 calc(var(--s-6) * -1); padding: var(--s-2) var(--s-6); scrollbar-width: none; }
    fieldset label { flex: none; }
    /* the row goes on beyond the edge: it fades there, and an arrow leads on */
    fieldset:global(.more-right) { mask-image: linear-gradient(to left, transparent var(--s-6), color-mix(in oklch, var(--c-text) 25%, transparent) var(--s-10), var(--c-text) calc(var(--s-12) + var(--s-6))); }
    fieldset:global(.more-left):not(:global(.more-right)) { mask-image: linear-gradient(to right, transparent, var(--c-text) var(--s-10)); }
    .further { position: absolute; z-index: 1; top: 50%; right: calc(var(--s-6) * -1); translate: 0 -50%; display: grid; place-items: center; width: var(--h-touch); height: var(--h-touch); padding: 0; border: 0; background: none; color: var(--c-text); }
    .shelf ul { margin-inline: calc(var(--s-6) * -1); padding-inline: var(--s-6); scroll-padding: var(--s-6); --gap: var(--s-6); }
    .shelf ul > :global(.tile) { flex-basis: 78%; }
    .filters { display: grid; grid-template-columns: minmax(0, 1fr); }
    .picks > select { flex: 1; }
  }
  @media (pointer: coarse) { fieldset label { height: var(--h-touch); } fieldset { gap: var(--s-4); } }
</style>
