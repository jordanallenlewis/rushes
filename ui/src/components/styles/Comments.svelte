<script lang="ts">
  import { onMount } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import { problemsOf, trouble, when } from '../../lib/styleWords';
  import type { StyleComment, StyleThread } from '../../lib/types';
  import SignIn from './SignIn.svelte';
  import ToAccount from './ToAccount.svelte';
  /** `writing`: false while the site takes nothing new. Reading and reporting go on. */
  let { id, author, writing: can = true, onreport }: { id: string; author: string; writing?: boolean; onreport: (what: { type: 'comment'; id: string; name: string }) => void } = $props();
  let list = $state.raw<StyleThread[] | null>(null); let failed = $state(''); let text = $state(''); let to = $state<StyleThread | null>(null); let answer = $state('');
  let busy = $state(false); let bad = $state(''); let you = $state(false); let writing = $state(false);
  const total = $derived((list ?? []).reduce((n, c) => n + (c.text ? 1 : 0) + c.replies.length, 0));
  async function load() { try { list = (await app.client.styleComments(id)).comments; failed = ''; } catch (e) { failed = trouble(e).title; } }
  onMount(() => void load());
  async function send(e: SubmitEvent, reply?: string) {
    e.preventDefault(); const said = (reply ? answer : text).trim(); if (!said || busy) return;
    busy = true; bad = ''; you = false;
    try { list = (await app.client.styleComment(id, said, reply)).comments; if (reply) { answer = ''; to = null; } else { text = ''; writing = false; } } catch (err) { const t = trouble(err); you = t.kind === 'you'; bad = [`${t.title}. ${t.text}`, ...problemsOf(err)].join(' '); } finally { busy = false; }
  }
  async function remove(c: StyleComment) { try { await app.client.styleUncomment(c.id); await load(); app.toast('ok', 'Your comment is gone.'); } catch (e) { app.toast('error', trouble(e).title, trouble(e).text); } }
  function reply(c: StyleThread) { to = c; answer = ''; bad = ''; writing = false; requestAnimationFrame(() => document.getElementById(`re-${c.id}`)?.focus()); }
  function write() { writing = true; to = null; bad = ''; requestAnimationFrame(() => document.getElementById('st-say')?.focus()); }
</script>

{#snippet said(c: StyleComment, thread: StyleThread)}
  {#if c.text}
    <div class="who"><b>{c.handle}</b>{#if c.author}<span class="chip">Author</span>{/if}<span>{when(c.at)}</span></div>
    <p class="words">{c.text}</p>
    <div class="acts small">
      {#if can}<button class="btn sm ghost" onclick={() => reply(thread)} aria-label="Reply to {c.handle}">Reply</button>{/if}
      {#if c.handle === hub.handle}<button class="btn sm ghost" onclick={() => remove(c)}>Delete</button>{:else}<button class="btn sm ghost" aria-label="Report the comment of {c.handle}" onclick={() => onreport({ type: 'comment', id: c.id, name: `the comment of ${c.handle}` })}>Report</button>{/if}
    </div>
  {:else}<p class="quiet">This comment was deleted.</p>{/if}
{/snippet}
{#snippet box(reply?: StyleThread)}
  {#if !hub.handle}<SignIn why="Sign in to comment. Comments are public, with your handle." /><button class="btn ghost back" onclick={() => { to = null; writing = false; }}>Not now</button>
  {:else}
    <form onsubmit={(e) => send(e, reply?.id)}>
      <label class="sr-only" for={reply ? `re-${reply.id}` : 'st-say'}>{reply ? `Your answer to ${reply.handle ?? 'this comment'}` : 'Your comment'}</label>
      {#if reply}<textarea class="input" id="re-{reply.id}" rows="2" maxlength="1000" bind:value={answer}></textarea>{:else}<textarea class="input" id="st-say" rows="3" maxlength="1000" placeholder={author === hub.handle ? 'Tell people something about your style' : `Ask ${author} something, or say how you use it`} bind:value={text}></textarea>{/if}
      {#if bad}<p class="bad" role="alert">{bad}</p>{#if you}<ToAccount />{/if}{/if}
      <div class="acts"><button class="btn lg" disabled={busy || !(reply ? answer : text).trim()}>{busy ? 'Sending…' : reply ? 'Reply' : 'Comment'}</button><button type="button" class="btn ghost" onclick={() => { to = null; writing = false; }}>Cancel</button><span class="quiet">Public, as {hub.handle}</span></div>
    </form>
  {/if}
{/snippet}

<section aria-labelledby="st-comments">
  <div class="head"><h2 id="st-comments">Comments</h2>{#if total}<span class="quiet num">{total}</span>{/if}{#if list && can && !writing}<button class="btn" onclick={write}>Write a comment</button>{/if}</div>
  {#if writing}{@render box()}{/if}
  {#if failed}<p class="quiet">{failed}. <button class="btn sm" onclick={load}>Try again</button></p>
  {:else if !list}<div class="skeleton" aria-busy="true"></div>
  {:else if !list.length && !writing}<p class="quiet">No comments yet.</p>
  {:else}
    <ul>{#each list as c (c.id)}<li>{@render said(c, c)}{#if c.replies.length}<ul class="replies">{#each c.replies as r (r.id)}<li>{@render said(r, c)}</li>{/each}</ul>{/if}{#if to?.id === c.id}<div class="answer">{@render box(c)}</div>{/if}</li>{/each}</ul>
  {/if}
</section>

<style>
  .back { justify-self: start; }
  section { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-5); }
  .head { display: flex; align-items: center; gap: var(--s-4); min-height: var(--h-md); }
  .head .btn { margin-left: auto; }
  .quiet, .who { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  form { display: grid; gap: var(--s-4); }
  textarea.input { width: 100%; height: auto; padding: var(--s-4); border-color: var(--c-line-strong); resize: vertical; }
  .acts { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); }
  .acts.small { gap: 0; margin-left: calc(var(--s-4) * -1); }
  .acts.small .btn { color: var(--c-muted); }
  .bad { color: var(--c-danger); }
  ul { display: grid; margin: 0; padding: 0; list-style: none; }
  li { display: grid; gap: var(--s-2); min-width: 0; padding: var(--s-5) 0 var(--s-3); border-top: 1px solid var(--c-line); }
  .replies { margin-top: var(--s-2); padding-left: var(--s-8); }
  .answer { padding: var(--s-4) 0 var(--s-4) var(--s-8); }
  .who { display: flex; align-items: center; gap: var(--s-4); min-width: 0; }
  .who b { min-width: 0; overflow: hidden; color: var(--c-text); font-size: var(--fs-md); font-weight: 550; text-overflow: ellipsis; }
  .who .chip { height: var(--s-6); padding: 0 var(--s-3); color: var(--c-text); }
  .words { white-space: pre-line; overflow-wrap: anywhere; user-select: text; }
  .skeleton { height: 64px; }
  @media (pointer: coarse) { .acts.small { gap: var(--s-4); } }
</style>
