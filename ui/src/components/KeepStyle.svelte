<!--
  "Keep any of this for your next video?" (#906): what the person decided while editing a finished video (`rushes keep`),
  one plain sentence each with its number and the older rule it goes against, each answered on its own: every video,
  only this video, ask me again. It opens by itself once, when the video is signed off; before that, and after it was
  closed, a quiet line on the Outputs page (`accepted` false: the video is finished) opens it. The other pages of the
  project only point to it (`brief`). Saving writes the "every video" rows into the profile in use or a new one; Undo
  takes exactly those out again.
-->
<script lang="ts">
  import { tick } from 'svelte';
  import type { KeepAnswer, KeepBody, KeepQuestion, KeepResult, RulesBody, StyleRules } from '../lib/types';
  import Icon from './Icon.svelte';

  interface KeepClient {
    keep(take: string, profile: string): Promise<KeepQuestion>;
    keepAnswer(take: string, profile: string, body: KeepBody): Promise<KeepResult>;
    keepPicture(take: string, profile: string, view: 'before' | 'after', rev: string): string;
    restoreProfile(profile: string, n: number): Promise<unknown>;
    changeRules?(profile: string, body: RulesBody): Promise<StyleRules>;
  }
  /** finished: the video is made, so its choices can be looked at; accepted: it is signed off, so it is time to ask.
   *  onwrote: values went into (or out of) the saved profile `name`. onrules: show the rules of that profile. */
  interface Props {
    take: string; profile: string; client: KeepClient; accepted: boolean; finished?: boolean; brief?: boolean; rules?: boolean; onopen?: () => void;
    onwrote?: (name: string, saved: Record<string, unknown>) => void; onrules?: (name: string) => void;
  }
  let { take, profile, client, accepted, finished = false, brief = false, rules: ruled = false, onopen, onwrote, onrules }: Props = $props();

  const CHOICES: [KeepAnswer, string][] = [['always', 'Every video'], ['video', 'Only this video'], ['again', 'Ask me again']];
  let q = $state<KeepQuestion | null>(null);
  let open = $state(false);
  let answers = $state<Record<string, KeepAnswer>>({});
  let copy = $state(false); // save as a new style instead of into the one in use
  let name = $state('');
  let busy = $state(false);
  let problem = $state('');
  let done = $state<KeepResult | null>(null);
  let undone = $state(false);
  let picture = $state<'none' | 'loading' | 'shown'>('none');
  let heading = $state<HTMLElement>();
  let said = $state<HTMLElement>();
  let opener = $state<HTMLButtonElement>();

  function show(next: KeepQuestion | null) {
    q = next;
    answers = Object.fromEntries((next?.rows ?? []).filter((r) => r.answer).map((r) => [r.key, r.answer as KeepAnswer]));
    copy = !!next && !next.own;
    name = next?.copy_name ?? '';
    picture = next?.picture ? 'loading' : 'none';
  }
  $effect(() => {
    const [t, p] = [take, profile];
    let dead = false;
    show(null); open = false; done = null; undone = false; problem = '';
    if (!accepted && (!finished || brief)) return;
    // a run this page cannot ask about (its profile is gone, an older video) has no question; that is no error to show
    client.keep(t, p).then((next) => { if (!dead) { show(next); open = accepted && next.ask; } }).catch(() => undefined);
    return () => { dead = true; };
  });

  const rows = $derived(q?.rows ?? []);
  const kept = $derived(rows.filter((r) => answers[r.key] === 'always').length);
  const answered = $derived(rows.some((r) => answers[r.key]));
  const why = (e: unknown, otherwise: string) => (e instanceof Error && e.message ? e.message : otherwise);

  async function openAgain() {
    done = null; undone = false; problem = '';
    open = true;
    await tick();
    heading?.focus();
  }
  async function send(body: KeepBody): Promise<KeepResult | null> {
    busy = true; problem = '';
    try {
      return await client.keepAnswer(take, profile, body);
    } catch (e) {
      problem = why(e, 'Could not save your choices.');
      return null;
    } finally { busy = false; }
  }
  /** Ask the server again. After a refused answer the person's choices stay, unless there is something else to choose. */
  async function refresh(refused = false) {
    try {
      const next = await client.keep(take, profile);
      if (!refused || next.rev !== q?.rev) show(next);
    } catch { /* what is shown stays */ }
  }
  async function save(e: SubmitEvent) {
    e.preventDefault();
    if (!q || busy || !answered) return;
    const chosen = q.rows;
    const result = await send({ rev: q.rev, answers: { ...answers }, ...(kept && copy ? { name: name.trim() } : {}) });
    await refresh(!result);
    if (!result) return;
    onwrote?.(result.profile, Object.fromEntries(chosen.filter((r) => result.written.includes(r.key)).map((r) => [r.key, r.proposed])));
    done = result; open = false;
    await tick();
    said?.focus();
  }
  async function close() {
    if (q?.ask && !(await send({ close: true }))) return;
    open = false;
    if (q) q = { ...q, ask: false };
    await tick();
    opener?.focus();
  }
  async function undo() {
    if (!done?.undo) return;
    busy = true; problem = '';
    try {
      if (ruled && client.changeRules) onwrote?.(done.profile, (await client.changeRules(done.profile, { undo: done.written })).saved ?? {});
      else await client.restoreProfile(done.profile, done.undo);
      undone = true;
      await refresh();
      await tick();
      said?.focus();
    } catch (e) { problem = why(e, 'Could not put the old version back.'); }
    finally { busy = false; }
  }
</script>

{#if brief}
  {#if q?.ask}
    <section class="bar" aria-label="Keep your choices" data-testid="keep-brief">
      <p>Keep any of this for your next video?</p>
      <button class="btn sm" onclick={() => onopen?.()}>Choose</button>
      <button class="btn sm ghost" disabled={busy} onclick={close}>Close</button>
      {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
    </section>
  {/if}
{:else if q && open}
  <section class="ask" aria-labelledby="keep-head" data-testid="keep-style" data-keep-clear>
    <form onsubmit={save}>
      <div class="main">
        <header>
          <h2 id="keep-head" tabindex="-1" bind:this={heading}>Keep any of this for your next video?</h2>
          <p class="note">You changed {rows.length === 1 ? 'this' : 'these'} while editing. For every video of this style, or only for this one? Nothing is saved until you choose.</p>
        </header>
        <div class="rows">
          {#each rows as r (r.key)}
            <fieldset data-keep={r.key} disabled={busy}>
              <legend>{r.says ?? r.label}</legend>
              {#if r.says}<p class="note">{r.why}</p>
              {:else}<p class="change"><span><span class="note">Before</span> {r.was}</span> <span><span class="note">In this video</span> <strong>{r.now}</strong></span></p>{/if}
              {#each r.conflicts ?? [] as c (c.says)}<p class="older" data-conflict={c.kind}><Icon name="warn" size={12} />{c.says}</p>{/each}
              <div class="choice">
                {#each CHOICES as [value, text] (value)}
                  <label class:on={answers[r.key] === value}><input type="radio" name="keep-{r.key}" {value} bind:group={answers[r.key]} />{text}</label>
                {/each}
              </div>
            </fieldset>
          {/each}
        </div>
        {#each q.locked ?? [] as r (r.key)}<p class="note"><Icon name="lock" size={12} /> {r.says}: not offered, because {r.label} is locked in {profile}.</p>{/each}
      </div>
      {#if picture !== 'none'}
        <div class="scene" class:loading={picture === 'loading'} role="group" aria-label="One scene of this video, before and after your changes">
          {#each [['before', 'Before'], ['after', 'In this video']] as const as [view, text] (view)}
            {#if view === 'before' || picture === 'shown'}
              <figure>
                <img src={client.keepPicture(take, profile, view, q.rev)} alt={view === 'before' ? 'The scene before your changes' : 'The same scene with your changes'}
                  onload={() => { if (view === 'before') picture = 'shown'; }} onerror={() => (picture = 'none')} />
                <figcaption>{text}</figcaption>
              </figure>
            {/if}
          {/each}
        </div>
      {/if}
      <footer>
        {#if problem}<p class="bad" role="alert" {@attach (el) => el.scrollIntoView?.({ block: 'nearest' })}>{problem}</p>{/if}
        {#if kept}
          {#if q.own}
            <label class="where">Save to
              <select class="input" bind:value={copy} disabled={busy}><option value={false}>{profile}</option><option value={true}>a new profile</option></select>
            </label>
          {/if}
          {#if copy}
            <label class="where">Name <input class="input" type="text" autocomplete="off" bind:value={name} maxlength="60" required disabled={busy} aria-describedby={q.own ? undefined : 'keep-copy'} /></label>
            {#if !q.own}<p class="note" id="keep-copy">{profile} is built in and stays as it is. Your choices go into a copy.</p>{/if}
          {/if}
        {/if}
        <span class="acts">
          <button type="button" class="btn ghost" disabled={busy} onclick={close}>Close</button>
          <button class="btn primary" disabled={busy || !answered}>{busy ? 'Saving' : kept ? `Keep ${kept}` : 'Save answers'}</button>
        </span>
      </footer>
    </form>
  </section>
{:else if q && (rows.length || done || q.locked?.length)}
  <section class="bar" aria-label="Keep your choices" data-testid="keep-closed">
    {#if done}
      <p role="status" tabindex="-1" bind:this={said}>
        {#if undone}{done.profile} is back to how it was.
        {:else if !done.written.length}Nothing was added to a profile.
        {:else if done.undo}Saved to {done.profile}. Your next video with it starts this way.
        {:else}Saved as {done.profile}. Pick it when you start your next video.{/if}
      </p>
      {#if done.undo && !undone}<button class="btn sm" disabled={busy} onclick={undo}>Undo</button>{/if}
      {#if onrules && done.written.length}<button class="btn sm ghost" onclick={() => onrules(done!.profile)}>See your rules</button>{/if}
    {:else if !rows.length}
      <p class="note"><Icon name="lock" size={12} /> {(q.locked ?? []).map((r) => r.says).join('. ')}: not offered for your style, because it is locked in {profile}.</p>
      {#if onrules}<button class="btn sm ghost" onclick={() => onrules(profile)}>See your rules</button>{/if}
    {:else}
      <p class="note">{rows.length === 1 ? 'One choice' : `${rows.length} choices`} from this video could be kept for the next one.</p>
    {/if}
    {#if rows.length}<button class="btn sm ghost" bind:this={opener} onclick={openAgain}>{done ? 'Change' : 'Look again'}</button>{/if}
    {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
  </section>
{/if}

<style>
  .ask { flex: none; max-height: 60dvh; overflow: auto; border-bottom: 1px solid var(--c-line); background: var(--c-surface); }
  form { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--s-4) var(--s-8); padding: var(--s-6); }
  .main { min-width: 0; }
  h2 { font-size: var(--fs-md); line-height: var(--lh-md); font-weight: var(--fw-md); }
  h2:focus, .bar p:focus { outline: none; }
  p { margin: 0; }
  .note { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .bad { flex-basis: 100%; color: var(--c-danger); font-size: var(--fs-sm); }
  .rows { margin-top: var(--s-4); }
  fieldset { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--s-2) var(--s-6); min-width: 0; margin: 0; padding: var(--s-4) 0; border: 0; border-top: 1px solid var(--c-line); }
  legend { float: left; padding: 0; } /* floated, a legend takes part in the grid */
  .change { grid-column: 1; display: flex; flex-wrap: wrap; gap: 0 var(--s-6); overflow-wrap: anywhere; }
  .change strong { font-weight: var(--fw-md); }
  .choice { grid-column: 2; grid-row: 1 / span 2; display: inline-flex; gap: var(--s-1); padding: var(--s-1); border-radius: var(--r-sm); background: var(--c-raised); }
  .choice label { position: relative; display: grid; place-items: center; min-height: var(--h-sm); padding: 0 var(--s-4); border-radius: var(--r-xs); color: var(--c-muted); font-size: var(--fs-sm); cursor: pointer; }
  .choice label:hover { color: var(--c-text); }
  .choice label.on { background: var(--c-accent-soft); color: var(--c-text); }
  .choice label:focus-within { outline: 2px solid var(--c-accent); outline-offset: 1px; }
  .choice input { position: absolute; inset: 0; margin: 0; opacity: 0; cursor: pointer; }
  .scene { display: flex; align-self: start; gap: var(--s-4); }
  .scene.loading { visibility: hidden; width: 0; height: 0; overflow: hidden; }
  fieldset > p { grid-column: 1; }
  .older { display: flex; align-items: baseline; gap: var(--s-2); color: var(--c-warning); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .older :global(svg) { flex: none; transform: translateY(1px); }
  figure { margin: 0; }
  .scene img { display: block; max-width: 220px; max-height: 180px; border-radius: var(--r-sm); }
  figcaption { margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  footer { grid-column: 1 / -1; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4) var(--s-6); }
  .where { display: inline-flex; align-items: center; gap: var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); }
  .where .input { width: auto; min-width: 0; }
  .acts { display: flex; gap: var(--s-3); margin-left: auto; }
  .bar { flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2) var(--s-4); padding: var(--s-3) var(--s-6); border-bottom: 1px solid var(--c-line); }
  @media (max-width: 1099px) { form { grid-template-columns: minmax(0, 1fr); } }
  @media (max-width: 600px) {
    form { padding: var(--s-5) var(--s-4); }
    fieldset { grid-template-columns: minmax(0, 1fr); }
    .choice { grid-column: 1; grid-row: auto; display: grid; grid-template-columns: auto 1fr 1fr; }
    .choice label { min-height: var(--h-touch); padding: 0 var(--s-3); text-align: center; }
    .scene img { max-width: 100%; }
    .where { flex: 1 1 100%; }
    .where .input { flex: 1; min-height: var(--h-touch); }
    .acts { flex: 1 1 100%; }
    .acts .btn { flex: 1; min-height: var(--h-touch); }
  }
  @media (pointer: coarse) { .choice label { min-height: var(--h-touch); } }
</style>
