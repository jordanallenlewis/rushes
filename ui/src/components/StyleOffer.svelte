<!--
  "Make this part of your style?" (#392): after feedback apply, the corrections you repeated across videos, one plain
  sentence each with its number and the older rule it goes against. "Every video" writes it into your own profile (with a
  built-in one, into your own copy of it), "Only this video" leaves the style alone and is remembered, so it is not
  offered again for the same videos. Quiet: nothing shows until `ask` counts an apply, or when no rule fires.
-->
<script lang="ts">
  import { shown } from '../lib/styleModel';
  import type { LearnRow, Learned, RulesBody, StyleLearn, StyleRules } from '../lib/types';
  import Suggestion from './Suggestion.svelte';

  interface LearnClient {
    profileLearn(profile: string): Promise<StyleLearn>;
    profileLearnAnswer(profile: string, body: { accept?: string[]; reject?: string[]; name?: string }): Promise<Learned>;
    changeRules?(profile: string, body: RulesBody): Promise<StyleRules>;
  }
  /** rules: the server changes single rules (capability style_rules). onwrote: values went into the saved profile `name`. onrules: show the rules of that profile. */
  interface Props { profile: string; client: LearnClient; ask: number; rules?: boolean; onwrote?: (name: string, saved: Record<string, unknown>) => void; onrules?: (name: string) => void }
  let { profile, client, ask, rules: ruled = false, onwrote, onrules }: Props = $props();

  let learned = $state<StyleLearn | null>(null);
  let closed = $state(false);
  let busy = $state(false);
  let copy = $state(''); // the profile made for a built-in one, once there is one
  let done = $state<{ key: string; name: string } | null>(null); // what Undo takes back
  let said = $state('');
  let problem = $state('');
  $effect(() => {
    const p = profile;
    if (!ask) return;
    let dead = false;
    closed = false; said = ''; problem = ''; done = null; copy = '';
    client.profileLearn(p).then((l) => { if (!dead) learned = l; }).catch(() => { if (!dead) learned = null; });
    return () => { dead = true; };
  });
  const rows = $derived((learned?.rows ?? []).filter((r) => r.rule !== 'answer')); // those are asked where they were answered: in the conversation
  const held = $derived((learned?.blocked_by_lock ?? []).filter((r) => r.rule !== 'answer')); // a lock keeps these out: said, not hidden
  const sentence = (r: LearnRow) => r.says ?? `${r.label ?? r.key}: ${shown(r.proposed)} instead of ${shown(r.current)}`;
  const seen = (r: LearnRow) => `You did this in ${r.evidence.takes.length} of ${r.evidence.of} videos: ${r.evidence.takes.join(', ')}`;
  const left = (r: LearnRow) => { if (learned) learned = { ...learned, rows: learned.rows.filter((x) => x.key !== r.key) }; };

  async function answer(r: LearnRow, every: boolean) {
    if (busy) return;
    busy = true; said = ''; problem = ''; done = null;
    try {
      if (!every) {
        await client.profileLearnAnswer(profile, { reject: [r.key] });
        said = 'It stays with this video. It is offered again only when you make the change in more videos.';
      } else {
        const name = learned?.own ? profile : copy || learned?.copy_name || `my-${profile}`;
        if (copy && ruled && client.changeRules) await client.changeRules(name, { set: { [r.key]: r.proposed } });
        else await client.profileLearnAnswer(profile, { accept: [r.key], ...(learned?.own ? {} : { name }) });
        if (!learned?.own) copy = name;
        said = learned?.own ? `Every video of ${name} now: ${sentence(r)}.` : `Saved in ${name}, your own copy of ${profile}. Pick it when you start your next video.`;
        done = ruled && client.changeRules ? { key: r.key, name } : null;
        onwrote?.(name, { [r.key]: r.proposed });
      }
      left(r);
    } catch (e) { problem = e instanceof Error ? e.message : 'Could not answer the suggestion.'; } finally { busy = false; }
  }
  async function undo() {
    if (!done || busy || !client.changeRules) return;
    busy = true; problem = '';
    try {
      const d = await client.changeRules(done.name, { undo: [done.key] });
      onwrote?.(done.name, d.saved ?? {});
      said = `Undone. ${done.name} is without it again.`; done = null;
    } catch (e) { problem = e instanceof Error ? e.message : 'Could not take it back.'; } finally { busy = false; }
  }
</script>

{#if !closed && (rows.length || held.length || said || problem)}
  <section class="offer panel" aria-labelledby="so-head" data-testid="style-offer" data-keep-clear>
    <header><h2 id="so-head">Make this part of your style?</h2><button class="btn sm ghost" onclick={() => (closed = true)}>{rows.length ? 'Not now' : 'Close'}</button></header>
    {#if rows.length}
      <p class="note">You made {rows.length === 1 ? 'this change' : 'these changes'} in most videos of {profile}. Nothing changes until you choose.</p>
      <ul>
        {#each rows as r (r.key)}
          <Suggestion id={r.key} says={sentence(r)} why={seen(r)} conflicts={r.conflicts}>
            <button class="btn sm" disabled={busy} onclick={() => answer(r, true)}>Every video</button>
            <button class="btn sm ghost" disabled={busy} onclick={() => answer(r, false)}>Only this video</button>
          </Suggestion>
        {/each}
      </ul>
      {#if !learned?.own && !copy}<p class="note">{profile} is built in and stays as it is. The first “Every video” makes your own copy, {learned?.copy_name ?? `my-${profile}`}.</p>{/if}
    {/if}
    {#each held as r (r.key)}<p class="note">{sentence(r)}: not offered, because it is locked in {profile}.</p>{/each}
    {#if onrules && held.length && !said}<button class="btn sm ghost rules" onclick={() => onrules(profile)}>See your rules</button>{/if}
    {#if said}<div class="said"><p role="status">{said}</p>{#if done}<button class="btn sm" disabled={busy} onclick={undo}>Undo</button>{/if}{#if onrules && (learned?.own || copy)}<button class="btn sm ghost" onclick={() => onrules(copy || profile)}>See your rules</button>{/if}</div>{/if}
    {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
  </section>
{/if}

<style>
  .offer { flex: none; display: flex; flex-direction: column; gap: var(--s-2); margin: var(--s-3) var(--s-4) 0; padding: var(--s-3) var(--s-4); max-height: 60vh; overflow: auto; }
  header { display: flex; align-items: center; gap: var(--s-4); }
  h2 { flex: 1; font-size: var(--fs-md); line-height: var(--lh-md); font-weight: var(--fw-md); }
  ul { list-style: none; margin: 0; padding: 0; }
  .note, .said p { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .said { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3) var(--s-4); }
  .rules { align-self: flex-start; }
  .bad { color: var(--c-danger); }
  @media (pointer: coarse) { .btn { min-height: var(--h-touch); } }
</style>
