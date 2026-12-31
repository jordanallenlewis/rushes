<script lang="ts">
  // Sharing a style of yours: all of it on one page, in the order people ask. What is it called, what becomes public,
  // what stays here, and then your own hand: the style's name typed.
  import { onMount, untrack } from 'svelte';
  import { app, styleHref } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import { saySettings } from '../../lib/styleSettings';
  import { problemsOf, sayLabel, trouble, type Trouble } from '../../lib/styleWords';
  import type { StylePlan } from '../../lib/types';
  import EmptyState from '../../components/EmptyState.svelte';
  import Icon from '../../components/Icon.svelte';
  import Toolbar from '../../components/Toolbar.svelte';
  import HubTrouble from '../../components/styles/HubTrouble.svelte';
  import SignIn from '../../components/styles/SignIn.svelte';
  import ToAccount from '../../components/styles/ToAccount.svelte';
  let { profile }: { profile: string } = $props();
  // svelte-ignore state_referenced_locally
  let name = $state(profile.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60));
  let good_for = $state(''); let not_for = $state(''); let changes = $state(''); let typed = $state('');
  let plan = $state.raw<StylePlan | null>(null); let wrong = $state.raw<Trouble | null>(null); let details = $state<string[]>([]); let checking = $state(false); let busy = $state(false); let you = $state(false); let done = $state.raw<StylePlan | null>(null); let refused = $state<string[]>([]); let ready = $state(false);
  const me = $derived(hub.handle); // only a change of the person counts, not every fresh look at the state
  const id = $derived(`${me}/${name}`);
  const matches = $derived(!!plan && typed.trim() === plan.style);
  /** Every setting that goes out, in words; what has none by its name. */
  const words = $derived(saySettings(plan?.settings ?? []));
  const said = $derived(({ good_for: good_for.trim(), not_for: not_for.trim(), changes: changes.trim(), name }));
  $effect(() => { document.title = `Share ${profile} · Rushes`; });
  onMount(async () => { await hub.load(); ready = true; });

  // every change of a text is looked at again: what is shown is what would be sent
  $effect(() => {
    if (!me || done) return;
    const body = Object.fromEntries(Object.entries(said).filter(([, v]) => v));
    const stop = new AbortController(); checking = true; refused = [];
    const t = setTimeout(async () => {
      try { plan = await app.client.stylePublish(profile, body, stop.signal); wrong = null; details = []; } catch (e) { if (stop.signal.aborted) return; plan = null; wrong = trouble(e); details = problemsOf(e); } finally { if (!stop.signal.aborted) checking = false; }
    }, untrack(() => (plan ? 400 : 0)));
    return () => { clearTimeout(t); stop.abort(); };
  });
  // a new version starts from what the page says today
  let filled = false;
  $effect(() => {
    if (!plan || filled) return;
    filled = true;
    if (plan.base > 0 && plan.status !== 'withdrawn') app.client.sharedStyle(plan.style).then((s) => { good_for ||= s.good_for; not_for ||= s.not_for; }).catch(() => undefined);
  });
  async function publish(e: SubmitEvent) {
    e.preventDefault(); if (!plan || !matches || busy || checking) return;
    busy = true; refused = []; you = false;
    try {
      const body = Object.fromEntries(Object.entries(said).filter(([, v]) => v));
      done = await app.client.stylePublish(profile, { ...body, base: plan.base, seen: plan.seen, confirm: typed.trim() });
      hub.styles = null; void hub.load();
    } catch (err) {
      // what the site said stays beside the button; what is shown above is looked at again, since it may have changed
      const t = trouble(err); you = t.kind === 'you'; const found = problemsOf(err); refused = found.length ? found : [t.kind === 'other' ? t.text : `${t.title}. ${t.text}`];
      await hub.load(); await again();
    } finally { busy = false; }
  }
  async function again() { try { plan = await app.client.stylePublish(profile, Object.fromEntries(Object.entries(said).filter(([, v]) => v))); wrong = null; } catch (e) { wrong = trouble(e); } }
  const whole = $derived(!!wrong && ['closed', 'off', 'unreachable', 'old', 'rests', 'you'].includes(wrong.kind));
</script>

<Toolbar crumbs={[{ label: 'Taste Library', href: '#/profiles' }, { label: profile, href: `#/profiles/${encodeURIComponent(profile)}` }, { label: 'Share' }]} />
<main class="page">
  <div class="wrap">
    {#if done}
      <EmptyState level={2} icon="check" title="{done.style} is public"><p>Anyone can find it now. It can take a few minutes until others can get it. {done.note ?? ''}</p><div class="acts mid"><a class="btn primary" href={styleHref(done.style)}>See its page</a><a class="btn" href="#/profiles/{encodeURIComponent(profile)}">Back to your tastes</a></div></EmptyState>
    {:else}
      <header><h1>Share {profile}</h1><p>Others can find it, use it and change it. Yours stays yours and does not change.</p></header>
      {#if ready && hub.state && !hub.state.enabled}<HubTrouble trouble={{ kind: 'off', title: 'Shared tastes are switched off', text: 'Switch them on to share a taste.' }} onagain={() => void again()} />
      {:else if whole && wrong}<HubTrouble trouble={wrong} onagain={() => void again()} />
      {:else if ready && !hub.handle}<SignIn plain why="Sign in first: your taste is shared under your handle, the name others see." />
      {:else if ready}
        <form onsubmit={publish} novalidate>
          <section>
            <h2>What people read</h2>
            <label><span>Name</span><input class="input" bind:value={name} maxlength="60" autocomplete="off" spellcheck="false" aria-describedby="sh-name" /><small id="sh-name">Shown as {id}. Small letters, digits and dashes.</small></label>
            <label><span>Good for (optional)</span><input class="input" bind:value={good_for} maxlength="200" placeholder="For which videos did you make it?" /></label>
            <label><span>Not for (optional)</span><input class="input" bind:value={not_for} maxlength="200" placeholder="When would you take another one?" /></label>
            {#if plan && plan.base > 0}<label><span>What is new in version {plan.version} (optional)</span><input class="input" bind:value={changes} maxlength="120" /></label>{/if}
            {#if wrong}<div class="bad" role="alert"><p>{wrong.text}</p>{#each details as d (d)}<p>{d}</p>{/each}</div>{/if}
          </section>
          {#if plan}
            <section class:dim={checking} aria-busy={checking} aria-labelledby="sh-public">
              <h2 id="sh-public">What becomes public</h2>
              <dl>
                <div><dt>By</dt><dd>{hub.handle}</dd></div><div><dt>Name</dt><dd>{plan.style.split('/')[1]}</dd></div>
                {#if plan.description}<div><dt>Description</dt><dd>{plan.description}<br /><small>From your taste. Change it there.</small></dd></div>{/if}
                {#if said.good_for}<div><dt>Good for</dt><dd>{said.good_for}</dd></div>{/if}{#if said.not_for}<div><dt>Not for</dt><dd>{said.not_for}</dd></div>{/if}{#if said.changes}<div><dt>What is new</dt><dd>{said.changes}</dd></div>{/if}
              </dl>
              {#each words.groups as g (g.name)}<h3>{g.name}</h3><dl>{#each g.rows as r (r.key)}<div><dt>{r.what}</dt><dd>{#if r.swatch}<i class="swatch" style:background={r.swatch}></i>{/if}{r.value}</dd></div>{/each}</dl>{/each}
              {#if words.fine.length}<h3>Finer points</h3><dl>{#each words.fine as r (r.key)}<div><dt>{r.what}</dt><dd>{r.value}</dd></div>{/each}</dl>{/if}
              <p class="quiet">With it go the usual settings it builds on, so that it looks the same everywhere.{#if plan.lock_says_you_set.length}{' '}That list also names {plan.lock_says_you_set.length === 1 ? 'a setting' : 'settings'} you changed, but not the value: {plan.lock_says_you_set.map((k) => sayLabel(k, k)).join(', ')}.{/if}</p>
              <details><summary>Show the exact files</summary><h3>The taste</h3><pre class="mono" data-testid="publish-file">{plan.file}</pre>{#if plan.lock}<h3>All settings</h3><pre class="mono" data-testid="publish-lock">{plan.lock}</pre>{/if}</details>
            </section>
            <section>
              <h2>What stays with you</h2>
              {#if plan.left_out.length}<p class="quiet">Rushes leaves these settings of yours out, and why:</p><dl>{#each plan.left_out as l (l.key)}<div><dd>{l.why.charAt(0).toUpperCase() + l.why.slice(1)}</dd><dt class="mono">{l.key}</dt></div>{/each}</dl>{:else}<p class="quiet">Nothing had to be left out. Your videos, files and names of folders are never part of a taste.</p>{/if}
            </section>
            <section class="last">
              <h2>Publish it</h2>
              {#if plan.status === 'withdrawn'}<p><b>You had withdrawn this taste.</b> Publishing makes it public again.</p>{/if}
              <p>Anyone may use and change it for good ({plan.licence}). You can withdraw it, but copies people have stay.</p>
              <label><span>Type <b class="mono">{plan.style}</b> to confirm</span><input class="input" bind:value={typed} autocomplete="off" autocapitalize="off" spellcheck="false" data-testid="publish-confirm" /></label>
              {#if refused.length}<div class="bad" role="alert" data-testid="publish-refused"><p><b>Not published.</b></p>{#each refused as r (r)}<p>{r}</p>{/each}{#if you}<ToAccount />{/if}</div>{/if}
              <div class="acts"><a class="btn ghost" href="#/profiles/{encodeURIComponent(profile)}">Cancel</a><button class="btn primary" disabled={!matches || busy || checking}>{busy ? 'Publishing…' : plan.base ? `Publish version ${plan.version}` : 'Publish'}</button></div>
            </section>
          {:else if checking && !wrong}<div class="skeleton" aria-busy="true"></div>{/if}
        </form>
      {/if}
    {/if}
  </div>
</main>

<style>
  .page { flex: 1; min-height: 0; overflow: auto; padding: var(--s-9) var(--s-9) var(--s-12); }
  .wrap { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-8); max-width: 640px; margin: 0 auto; }
  h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); overflow-wrap: anywhere; }
  header p { margin-top: var(--s-3); color: var(--c-muted); }
  form { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-9); }
  section { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-5); transition: opacity var(--m-fast) linear; }
  .dim { opacity: 0.6; }
  label { display: grid; gap: var(--s-3); } label .input { width: 100%; border-color: var(--c-line-strong); } label b { font-weight: 600; overflow-wrap: anywhere; user-select: text; }
  small, .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  dl { margin: 0; } dl > div { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); gap: var(--s-5); padding: var(--s-4) 0; border-bottom: 1px solid var(--c-line); } dt { color: var(--c-muted); overflow-wrap: anywhere; } dd { margin: 0; overflow-wrap: anywhere; }
  summary { width: fit-content; color: var(--c-muted); cursor: pointer; } pre { margin: var(--s-4) 0 0; padding: var(--s-6); overflow: auto; border-radius: var(--r-md); background: var(--c-raised); font-size: var(--fs-sm); line-height: var(--lh-md); user-select: text; }
  h3 { margin-top: var(--s-5); font-size: var(--fs-md); } pre { max-height: 320px; }
  .swatch { display: inline-block; width: 12px; height: 12px; margin-right: var(--s-3); border-radius: var(--r-xs); box-shadow: 0 0 0 1px var(--c-line-strong); vertical-align: -1px; }
  .last { padding-top: var(--s-7); border-top: 1px solid var(--c-line); }
  .acts { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: var(--s-4); } .acts.mid { justify-content: center; margin-top: var(--s-6); }
  .bad { color: var(--c-danger); } .skeleton { height: 280px; }
  @media (max-width: 600px) { .page { padding: var(--s-7) var(--s-6) var(--s-11); } }
  @media (pointer: coarse) { summary { line-height: var(--h-touch); } }
</style>
