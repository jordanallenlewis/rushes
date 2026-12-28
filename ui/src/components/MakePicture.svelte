<script lang="ts">
  // Make a clip or a picture for one part (#1099): say what is to be seen, look at a few versions side by side, use one.
  // Which service, where, how long and what it costs stand beside the button. Using one is an ordinary edit.
  import { tick, untrack } from 'svelte';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { checkedText, costText, going, groupsOf, jobShare, jobText, KINDS, makeText, placeOf, sizeText, timeText, useVersion, type Group, type MadeKind, type MadePicture, type MadePlan } from '../lib/madePictures';
  import { messageOf } from '../lib/madeSession.svelte';
  import { reducedMotion } from '../lib/motion';
  import { shell } from '../lib/shell.svelte';
  import { laidOver, lay, nameOf } from '../lib/storyboard';
  import Icon from './Icon.svelte';
  import Select from './Select.svelte';

  const GUIDE = 'https://github.com/jordanallenlewis/rushes/blob/main/docs/how-to/make-pictures.md';
  let { b, id, open = $bindable(false) }: { b: BoardSession; id: string; open?: boolean } = $props();
  const m = $derived(b.made);
  const beat = $derived(b.beats.get(id)!);
  const part = $derived(b.now!.parts.find((p) => p.id === id)!);
  const laid = $derived(new Set(laidOver(beat, part).map((x) => x.seen.file)));
  const groups = $derived(groupsOf(m.pictures, id));
  const mine = $derived(groups.reduce((n, g) => n + g.rows.length, 0));
  const job = $derived(m.job(id));
  const busy = $derived(!!job && going(job));

  let plan = $state.raw<MadePlan | null>(null);
  let kind = $state<MadeKind>('clip');
  let request = $state('');
  let typed = $state(false);
  let like = $state<string | null>(null);
  let versions = $state(3);
  let service = $state('');
  let problem = $state('');
  let sending = $state(false);
  let unfolded = $state<boolean | null>(null);
  let large = $state<string | null>(null);
  let box = $state<HTMLTextAreaElement>();
  let form = $state<HTMLElement>();
  let playing = $state(!reducedMotion());

  function preview(video: HTMLVideoElement) {
    $effect(() => {
      if (playing) void video.play().catch(() => {});
      else video.pause();
    });
  }

  const services = $derived(plan?.kinds[kind].services ?? []);
  /** One that may cost money, or is elsewhere, is never chosen for a person: they pick it, and see what it costs. */
  const own = $derived(services.filter((s) => s.local && s.cost.kind === 'free'));
  const chosen = $derived(services.find((s) => s.id === service) ?? own.find((s) => s.ready) ?? own[0]);
  const styles = $derived(m.pictures.filter((r) => (r.kind === 'drawing') === (kind === 'drawing')).reverse());
  /** The chosen look, where it fits what is made: a photo does not take the look of a drawing. */
  const same = $derived(styles.some((r) => r.file === like) ? like : null);
  const shown = $derived(unfolded ?? !groups.some((g) => g.rows.some((r) => laid.has(r.file))));

  const which = $derived(id); // the same part read again is no other part: what was typed stays
  $effect(() => {
    void which;
    untrack(() => { open = false; plan = null; typed = false; request = problem = service = ''; unfolded = large = null; });
  });
  $effect(() => { if (mine && shown) m.seen(id); });
  $effect(() => { if (open && !plan) void untrack(look); });

  async function look() {
    const at = id;
    problem = '';
    try {
      const got = (await b.client.storyboardPictures(b.take, b.profile, at)).plan ?? null;
      if (at !== id || !open) return;
      plan = got;
      if (!got) return;
      if (!typed) { request = got.request; versions = got.versions; like = got.like; }
      if (!services.some((s) => s.ready) && got.kinds.still.services.some((s) => s.ready)) kind = 'still';
      await tick();
      if (shell.phone) form?.scrollIntoView({ block: 'end' });
      else if (!typed) box?.focus();
      // a model may say it better than the words of the part do; what a person typed stays
      const better = await b.client.storyboardRequest(b.take, b.profile, at);
      if (at === id && !typed && better.by === 'model') request = better.request;
    } catch (e) {
      if (at === id && !plan) problem = messageOf(e);
    }
  }
  async function act(what: () => Promise<void>) {
    sending = true;
    problem = '';
    try { await what(); } catch (e) { problem = messageOf(e); } finally { sending = false; }
  }
  function make() {
    if (!chosen || !request.trim()) return;
    void act(async () => {
      await m.act({ do: 'make', part: id, kind, request: request.trim(), versions, service: chosen.id, ...(same ? { like: same } : {}) });
      open = false;
      unfolded = true;
    });
  }
  /** The same request again, or one to be changed: what it takes is on the page before it starts. */
  async function again(g: Group, change: boolean) {
    typed = true;
    kind = g.kind;
    request = g.request;
    like = g.like;
    open = true;
    await tick();
    form?.scrollIntoView({ block: shell.phone ? 'end' : 'nearest' });
    if (change) box?.select();
  }
  function use(v: MadePicture) {
    const to = useVersion(beat, part, b.answer!.words[id], v, m.pictures);
    if (to) b.edit(`Shows a made ${v.kind === 'clip' ? 'clip' : 'picture'}${to.instead ? ' in place of another' : ''} on “${nameOf(beat)}”`, lay(id, to.rows));
  }
</script>

{#snippet media(v: MadePicture)}
  {#if v.kind === 'clip'}
    <!-- svelte-ignore a11y_media_has_caption -->
    <video src={b.media.light(v.key, 0)} poster={b.media.still(v.key, 0)} use:preview loop muted playsinline disablepictureinpicture></video>
  {:else}<img src={b.media.still(v.key, 0)} alt="" />{/if}
{/snippet}

{#if open}
  <section class="make" bind:this={form} aria-label="Make a picture">
    <div class="seg" role="group" aria-label="What to make">
      {#each KINDS as [k, label] (k)}<button aria-pressed={kind === k} onclick={() => (kind = k)}>{label}</button>{/each}
    </div>
    <label><span>What is to be seen?</span>
      <textarea class="input" rows="3" maxlength="600" bind:this={box} bind:value={request} oninput={() => (typed = true)} placeholder={plan ? 'The harbour wall at low water, fog' : 'Looking at the part'}></textarea></label>
    {#if plan}
      <p class="muted">Look: {plan.kinds[kind].look}</p>
      {#if styles.length}
        <div class="like" role="group" aria-label="Same look as">
          <span>Same look as</span>
          <div>
            <button class="none" aria-pressed={!same} onclick={() => (like = null)}>None</button>
            {#each styles as r (r.file)}<button class="pic" aria-pressed={same === r.file} aria-label="The look of “{r.request}”" title={r.request} onclick={() => (like = r.file)}><img src={b.media.still(r.key, 0)} alt="" /></button>{/each}
          </div>
          {#if same && chosen && !chosen.style}<small>{chosen.name} takes the look in words, not as a picture.</small>{/if}
        </div>
      {/if}
      {#if services.length}
        <div class="row"><span>Versions</span>
          <div class="seg" role="group" aria-label="Versions">{#each [2, 3, 4] as n (n)}<button aria-pressed={versions === n} onclick={() => (versions = n)}>{n}</button>{/each}</div></div>
        <div class="row"><span>Made by</span>
          {#if services.length > 1 || !chosen || chosen.id === service}<Select aria-label="Made by" value={chosen?.id ?? ''} onchange={(e) => (service = e.currentTarget.value)}>{#if !chosen}<option value="" disabled>Choose who makes it</option>{/if}{#each services as s (s.id)}<option value={s.id}>{s.name} {placeOf(s)}</option>{/each}</Select>
          {:else}<span class="who">{chosen.name} {placeOf(chosen)}</span>{/if}</div>
        {#if !chosen}<p class="facts">None of these is free and on your own computers. Choose one to see what it costs.</p>
        {:else if chosen.ready}<p class="facts num">{timeText(chosen, versions)}. {costText(chosen.cost, versions)}.</p>
        {:else}<p class="trouble"><Icon name="warn" size={14} /><span>{chosen.why}</span></p>{/if}
      {:else}
        <p class="trouble"><Icon name="warn" size={14} /><span>No service that makes {kind === 'clip' ? 'clips' : 'pictures'} is set up yet. Rushes can use one on this computer or on a paired one. <a href={GUIDE} target="_blank" rel="noreferrer">How to set one up</a></span></p>
      {/if}
    {/if}
    <div class="do">
      {#if chosen && !chosen.ready}<button class="btn" onclick={() => { plan = null; }}>Look again</button>
      {:else}<button class="btn" disabled={!chosen || !request.trim() || sending || busy} onclick={make}>{makeText(kind, versions)}</button>{/if}
      <button class="btn ghost" onclick={() => (open = false)}>Close</button>
    </div>
  </section>
{/if}

{#if problem}<p class="trouble" role="alert"><Icon name="warn" size={14} /><span>{problem}</span></p>{/if}

{#if job && busy}
  <div class="going" role="status">
    <span class="text"><b>{job.request || 'A picture for this part'}</b><small class="num">{jobText(job)}{job.name ? `, ${placeOf(job)}` : ''}</small></span>
    <button class="btn sm ghost" disabled={sending} onclick={() => act(() => m.act({ do: 'stop', job: job.id }))}>Stop</button>
    <progress max="1" value={jobShare(job)} aria-label="How far it is"></progress>
  </div>
{:else if job?.state === 'failed'}
  <p class="trouble" role="alert"><Icon name="warn" size={14} /><span>{job.error}</span></p>
{:else if job && job.problems.length}
  <p class="trouble"><Icon name="warn" size={14} /><span>{job.made.length} of {job.versions} were made. {job.problems.at(-1)}</span></p>
{/if}

{#if mine}
  <section class="made" aria-label="Made for this part">
    <button class="fold" aria-expanded={shown} onclick={() => (unfolded = !shown)}><span>Made for this part</span><span class="num count">{mine} {mine === 1 ? 'version' : 'versions'}</span><Icon name={shown ? 'chevron-down' : 'chevron-right'} size={14} /></button>
    {#if shown}
      {#if groups.some((g) => g.kind === 'clip')}
        <div class="do"><button class="btn sm ghost" onclick={() => (playing = !playing)}>{playing ? 'Pause previews' : 'Play previews'}</button></div>
      {/if}
      {#each groups as g (g.job)}
        {@const why = g.rows.find((r) => !r.looked.model)?.looked}
        <div class="group">
          <p class="asked">{g.request}</p>
          <ul>
            {#each g.rows as v, i (v.file)}
              <li class:large={large === v.file}>
                <button class="view" aria-label="Version {i + 1}, {large === v.file ? 'smaller' : 'larger'}" onclick={() => (large = large === v.file ? null : v.file)} style:aspect-ratio="{v.width} / {v.height}">{@render media(v)}</button>
                <p class="under"><small class="num">Version {i + 1}, {sizeText(v)}</small></p>
                {#if v.doubts.length}<p class="doubt"><Icon name="warn" size={12} /><span>{v.doubts[0].say}</span></p>{/if}
                <div class="acts">
                  {#if laid.has(v.file)}<span class="used"><Icon name="check" size={14} />In the video</span>
                  {:else}<button class="btn sm" aria-label="Use version {i + 1}" onclick={() => use(v)}>Use it</button>
                    <button class="btn sm ghost icon" aria-label="Delete version {i + 1}" title="Delete" disabled={sending} onclick={() => act(() => m.act({ do: 'delete', file: v.file }))}><Icon name="trash" size={14} /></button>{/if}
                </div>
              </li>
            {/each}
          </ul>
          {#if why}<p class="muted small">{checkedText(why)}</p>{/if}
          {#if !busy}<div class="do"><button class="btn sm ghost" onclick={() => again(g, false)}>Make others</button><button class="btn sm ghost" onclick={() => again(g, true)}>Change the request</button></div>{/if}
        </div>
      {/each}
    {/if}
  </section>
{/if}

<style>
  .make, .made { display: flex; flex-direction: column; gap: var(--s-4); margin-top: var(--s-2); padding: var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-md); }
  .make { scroll-margin-bottom: calc(80px + env(safe-area-inset-bottom)); }
  .make .seg { align-self: stretch; }
  .make > .seg button { flex: 1; }
  label, .like { display: flex; flex-direction: column; gap: var(--s-2); }
  label > span, .row > span:first-child, .like > span { color: var(--c-muted); }
  textarea { display: block; width: 100%; height: auto; padding: var(--s-3) var(--s-4); resize: none; field-sizing: content; line-height: var(--lh-md); }
  .muted, small { color: var(--c-muted); }
  small, .small, .doubt, .facts { font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .like > div { display: flex; overflow-x: auto; padding: 2px; gap: var(--s-2); }
  .like button { flex: none; height: 36px; padding: 0; overflow: hidden; border: 0; border-radius: var(--r-sm); background: var(--c-raised); color: var(--c-muted); }
  .like .pic { width: 64px; }
  .like .none { padding: 0 var(--s-4); font-size: var(--fs-sm); }
  .like [aria-pressed='true'] { outline: 2px solid var(--c-text); outline-offset: -2px; color: var(--c-text); }
  .like img, .view img, .view video { display: block; width: 100%; height: 100%; object-fit: cover; }
  .row { display: grid; grid-template-columns: 64px 1fr; align-items: center; gap: var(--s-4); min-height: var(--h-sm); }
  .row .seg { justify-self: start; }
  .trouble, .doubt { display: flex; gap: var(--s-3); }
  .trouble :global(svg), .doubt :global(svg) { flex: none; margin-top: var(--s-1); color: var(--c-warning); }
  .do, .acts { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2); }
  .going { display: grid; grid-template-columns: 1fr auto; align-items: center; gap: var(--s-2) var(--s-4); padding: var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-md); }
  .going .text { display: flex; flex-direction: column; min-width: 0; }
  .going b { overflow: hidden; font-weight: var(--fw-md); text-overflow: ellipsis; white-space: nowrap; }
  progress { grid-column: 1 / -1; appearance: none; width: 100%; height: 4px; overflow: hidden; border: 0; border-radius: var(--r-xs); background: var(--c-raised); }
  progress::-webkit-progress-bar { background: var(--c-raised); }
  progress::-webkit-progress-value { background: var(--c-text); transition: width var(--m-base) var(--ease); }
  @media (prefers-reduced-motion: reduce) { progress::-webkit-progress-value { transition: none; } }
  progress::-moz-progress-bar { background: var(--c-text); }
  .fold { display: flex; align-items: center; gap: var(--s-3); padding: 0; border: 0; background: none; color: var(--c-muted); font-size: var(--fs-sm); text-align: left; }
  .fold :global(svg) { margin-left: auto; }
  .count { color: var(--c-faint); }
  .group { display: flex; flex-direction: column; gap: var(--s-3); }
  .group + .group { padding-top: var(--s-4); border-top: 1px solid var(--c-line); }
  .asked { overflow-wrap: anywhere; }
  ul { display: grid; grid-template-columns: repeat(auto-fill, minmax(124px, 1fr)); gap: var(--s-5) var(--s-4); margin: 0; padding: 0; list-style: none; }
  li { display: flex; flex-direction: column; gap: var(--s-2); min-width: 0; }
  li.large { grid-column: 1 / -1; }
  .view { width: 100%; padding: 0; overflow: hidden; border: 0; border-radius: var(--r-sm); background: var(--c-raised); cursor: zoom-in; }
  .large .view { cursor: zoom-out; }
  .acts { margin-top: auto; }
  .used { display: inline-flex; align-items: center; gap: var(--s-2); min-height: var(--h-xs); color: var(--c-muted); font-size: var(--fs-sm); }
  .used :global(svg) { color: var(--c-success); }
  @media (pointer: coarse) { .fold { min-height: var(--h-touch); } .like button { height: var(--h-touch); } .like .pic { width: 78px; } }
</style>
