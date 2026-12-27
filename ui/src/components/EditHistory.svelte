<script lang="ts">
  // Every change of the edit, newest first, with who made it (#850). Each can be undone and put back on its own, in any
  // order; a named version can be compared and gone back to. Nothing here starts a run except "Update the video".
  import { flip } from 'svelte/animate';
  import { app } from '../lib/app.svelte';
  import { commands } from '../lib/commands.svelte';
  import { whoMade } from '../lib/editHistory.svelte';
  import { reducedMotion } from '../lib/motion';
  import { headline } from '../lib/runModel';
  import type { Session } from '../lib/session.svelte';
  import type { EditDifference } from '../lib/types';
  import Icon from './Icon.svelte';

  let { s, readOnly = false, onupdate, onclose }: { s: Session; readOnly?: boolean; onupdate?: () => void; onclose?: () => void } = $props();
  const PAGE = 60;

  const h = $derived(s.edits);
  const view = $derived(s.edits.view);
  const changes = $derived([...(view?.changes ?? [])].reverse());
  const versions = $derived([...(view?.versions ?? [])].reverse());
  let shown = $state(PAGE);
  let naming = $state(false);
  let name = $state('');
  let compared = $state<{ op: string; other: string; rows: EditDifference[] | null } | null>(null);
  const undoKeys = $derived(commands.shown('edits.undo', 'Mod+Z'));
  const redoKeys = $derived(commands.shown('edits.redo', 'Mod+Shift+Z'));
  const waits = $derived(view?.waiting ?? null);
  const steps = $derived(waits?.stages.map((n) => headline(n)).join(', ') ?? '');

  const when = (at: string) => {
    const d = new Date(at);
    const today = d.toDateString() === new Date().toDateString();
    return d.toLocaleString([], today ? { hour: '2-digit', minute: '2-digit' } : { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  };
  const focus = (el: HTMLInputElement) => el.focus();

  async function saveName(e: SubmitEvent) {
    e.preventDefault();
    const text = name.trim();
    if (!text) return;
    await h.step({ action: 'name', name: text });
    if (h.view?.versions.some((v) => v.name === text.replace(/\s+/g, ' '))) { naming = false; name = ''; }
  }
  async function compare(op: string, other = '') {
    compared = { op, other, rows: null };
    try {
      const got = await app.client.compareEdits(s.take, op, other || undefined);
      if (compared?.op === op && compared.other === other) compared = { op, other, rows: got.differences };
    } catch (e) {
      compared = null;
      app.error(e, 'Could not compare the versions');
    }
  }
  // a comparison is about a moment: any step makes it old
  let seen = '';
  $effect(() => {
    const now = `${view?.total}`;
    if (seen && seen !== now) compared = null;
    seen = now;
  });
</script>

<section class="history" aria-label="History">
  <header>
    <h2>History</h2>
    <button class="btn icon ghost" aria-label="Undo" title="Undo ({undoKeys})" disabled={!s.canUndoAny || readOnly} onclick={() => void s.undoAny()}><Icon name="undo" /></button>
    <button class="btn icon ghost" aria-label="Redo" title="Redo ({redoKeys})" disabled={!s.canRedoAny || readOnly} onclick={() => void s.redoAny()}><Icon name="redo" /></button>
    {#if onclose}<button class="btn icon ghost" aria-label="Close the history" onclick={onclose}><Icon name="x" /></button>{/if}
  </header>
  <p class="said" role="status">{h.said}</p>

  <div class="scroll">
    {#if s.proposed}
      <section class="pad">
        <h3>Next update</h3>
        {#each s.rejections as [id] (id)}
          {@const d = s.decisions?.find(x => x.id === id)}
          <p class="line">{d?.kind === 'removed' ? 'Bring back' : 'Remove'} {d?.label ?? id}
            {#if !readOnly}<button class="btn sm ghost" onclick={() => s.edit((fb, changes) => {
              const votes = { ...fb.votes };
              delete votes[id];
              return { fb: { ...fb, votes }, changes };
            }, id)}>Undo</button>{/if}
          </p>
        {/each}
        {#each s.changes as change (change.id)}
          <p class="line">{change.label}
            {#if !readOnly}<button class="btn sm ghost" onclick={() => s.edit((fb, changes) => ({ fb, changes: changes.filter(x => x.id !== change.id) }), change.id)}>Undo</button>{/if}
          </p>
        {/each}
      </section>
    {/if}
    {#if h.failed && !view}<p class="muted pad">The history could not be read: {h.failed}</p>{/if}
    {#if view && (waits || !view.written)}
      <div class="waits">
        {#if !view.written}<p>A run is working with the edit as it was. Your changes are kept and reach the edit when it ends.</p>
        {:else if waits}
          <p>The video does not show the last changes yet.</p>
          <p class="quiet" title={steps}>{waits.say}</p>
          {#if onupdate && !readOnly}<button class="btn" disabled={!!s.active} onclick={onupdate}>Update the video</button>{/if}
        {/if}
      </div>
    {/if}

    {#if view && (changes.length || versions.length)}
      <section aria-label="Named versions" class="versions">
        <div class="line"><h3>Named versions</h3>{#if !naming && !readOnly}<button class="btn sm ghost" onclick={() => (naming = true)}>Name this version</button>{/if}</div>
        {#if naming}
          <form onsubmit={saveName}>
            <input class="input" use:focus bind:value={name} maxlength="80" aria-label="Name of this version" placeholder="Before the shorter opening" onkeydown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); naming = false; } }} />
            <button class="btn" type="submit" disabled={!name.trim() || h.busy}>Save</button>
            <button class="btn ghost" type="button" onclick={() => (naming = false)}>Cancel</button>
          </form>
        {/if}
        {#if versions.length}
          <ul>
            {#each versions as v (v.op)}
              <li>
                <div class="what"><p>{v.name}</p><small>{whoMade(v.by)}, <time datetime={v.at}>{when(v.at)}</time></small></div>
                <div class="acts">
                  <button class="btn sm ghost" aria-label="Compare “{v.name}” with now" aria-expanded={compared?.op === v.op} onclick={() => (compared?.op === v.op ? (compared = null) : void compare(v.op))}>Compare</button>
                  {#if !readOnly}<button class="btn sm ghost" aria-label="Go back to “{v.name}”" disabled={h.busy} onclick={() => void h.step({ action: 'back', op: v.op })}>Go back</button>
                  <button class="btn icon sm ghost" aria-label="Take the name “{v.name}” away" title="Take the name away. The changes stay." disabled={h.busy} onclick={() => void h.step({ action: 'forget', op: v.op })}><Icon name="x" size={12} /></button>{/if}
                </div>
                {#if compared?.op === v.op}
                  <div class="compare" role="region" aria-label="“{v.name}” compared">
                    {#if versions.length > 1}
                      <label>with <select class="input" value={compared.other} onchange={(e) => void compare(v.op, e.currentTarget.value)}>
                        <option value="">the edit now</option>
                        {#each versions.filter((x) => x.op !== v.op) as x (x.op)}<option value={x.op}>{x.name}</option>{/each}
                      </select></label>
                    {/if}
                    {#if !compared.rows}<p class="quiet">Comparing</p>
                    {:else if !compared.rows.length}<p class="quiet">The same edit.</p>
                    {:else}
                      <ul class="diff">{#each compared.rows as r (r.entry)}<li>{r.say.replace(/only in the first$/, `only in “${v.name}”`).replace(/only in the second$/, compared.other ? 'only in the other' : 'only in the edit now')}</li>{/each}</ul>
                    {/if}
                  </div>
                {/if}
              </li>
            {/each}
          </ul>
        {/if}
      </section>
    {/if}

    {#if changes.length}
      <section aria-label="Changes">
        <h3>Changes</h3>
        <ol>
          {#each changes.slice(0, shown) as c (c.op)}
            <li class:off={c.state === 'undone'} animate:flip={{ duration: reducedMotion() ? 0 : 180 }}>
              <div class="what">
                <p class="say">{c.say}</p>
                {#each c.why as line (line)}<p class="quiet">{line}</p>{/each}
                <small>{whoMade(c.by)}, <time datetime={c.at}>{when(c.at)}</time>{c.state === 'undone' ? ', undone' : ''}</small>
              </div>
              {#if !readOnly}
                <div class="acts">
                  {#if c.state === 'undone'}<button class="btn sm" aria-label="Put back: {c.say}" disabled={h.busy} onclick={() => void h.redo(c.op)}>Put back</button>
                  {:else}
                    {#if c.op !== changes[0].op}<button class="btn icon sm ghost" aria-label="Go back to here: {c.say}" title="Go back to here: undo everything after it" disabled={h.busy} onclick={() => void h.step({ action: 'back', op: c.op })}><Icon name="clock" size={13} /></button>{/if}
                    <button class="btn sm ghost" aria-label="Undo: {c.say}" disabled={h.busy} onclick={() => void h.undo(c.op)}>Undo</button>
                  {/if}
                </div>
              {/if}
            </li>
          {/each}
        </ol>
        {#if changes.length > shown}<button class="btn ghost" onclick={() => (shown += PAGE)}>Show older changes ({changes.length - shown})</button>
        {:else if !readOnly && view?.undo}<button class="btn sm ghost start" disabled={h.busy} onclick={() => void h.step({ action: 'back', op: 'start' })}>Go back to before the first change</button>{/if}
      </section>
    {:else if view}
      <p class="muted pad">Nothing changed yet. Every change you or the agent make shows here, and each one can be undone on its own.</p>
    {/if}
  </div>
</section>

<style>
  .history { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; background: var(--c-surface); }
  header { flex: none; display: flex; align-items: center; gap: var(--s-2); padding: var(--s-4) var(--s-5) 0; }
  h2 { flex: 1; font-size: var(--fs-md); line-height: var(--lh-md); font-weight: 600; }
  h3 { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); font-weight: 500; }
  .said { flex: none; min-height: var(--lh-sm); padding: 0 var(--s-5) var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .scroll { flex: 1; min-height: 0; overflow: auto; padding: 0 var(--s-5) var(--s-6); }
  .scroll > section { padding-top: var(--s-5); border-top: 1px solid var(--c-line); }
  .pad { padding-top: var(--s-5); }
  .waits { display: grid; justify-items: start; gap: var(--s-3); padding: var(--s-5) 0; border-top: 1px solid var(--c-line); }
  .versions { padding-bottom: var(--s-5); }
  .line { display: flex; align-items: center; justify-content: space-between; min-height: var(--h-sm); }
  form { display: flex; flex-wrap: wrap; gap: var(--s-3); padding: var(--s-3) 0; }
  form .input { flex: 1 1 100%; min-width: 0; }
  ol, ul { display: flex; flex-direction: column; margin: 0; padding: 0; list-style: none; }
  ol > li, .versions > ul > li { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: var(--s-2) var(--s-4); padding: var(--s-4) 0; }
  ol > li + li, .versions > ul > li + li { border-top: 1px solid var(--c-line); }
  .what { flex: 1 1 0; min-width: 0; overflow-wrap: anywhere; }
  .acts { flex: none; display: flex; align-items: center; gap: var(--s-1); }
  .off .say { color: var(--c-faint); text-decoration: line-through; text-decoration-color: var(--c-line-strong); }
  .quiet, small { display: block; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .compare { flex: 1 1 100%; display: grid; gap: var(--s-3); padding: var(--s-2) 0 var(--s-2) var(--s-5); border-left: 1px solid var(--c-line); }
  .compare label { display: flex; align-items: center; gap: var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); }
  .compare select { flex: 1; min-width: 0; font-size: var(--fs-sm); }
  .diff { gap: var(--s-1); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .start { margin: var(--s-3) 0 0 calc(-1 * var(--s-4)); color: var(--c-muted); }
  @media (pointer: coarse) {
    .versions .what { flex-basis: 100%; }
    .versions .acts { margin-left: calc(-1 * var(--s-4)); }
    .acts { gap: var(--s-4); }
  }
</style>
