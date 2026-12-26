<script lang="ts">
  // Why there is nothing to show, and the one way on.
  import { hub } from '../../lib/hub.svelte';
  import type { Trouble } from '../../lib/styleWords';
  import { FILES_URL } from '../../lib/home';
  import EmptyState from '../EmptyState.svelte';
  import Icon from '../Icon.svelte';
  import ToAccount from './ToAccount.svelte';
  /** `style`: the page of that one asks, so the way back to all of them is offered too. */
  let { trouble, onagain, style = '' }: { trouble: Trouble; onagain: () => void; style?: string } = $props();
  const icon = $derived(({ closed: 'clock', off: 'eye-off', unreachable: 'cloud', gone: 'question', blocked: 'octagon', old: 'lock', signed_out: 'person', busy: 'clock', rests: 'clock', you: 'person', other: 'warn' })[trouble.kind]);
</script>

<div class="trouble" data-trouble={trouble.kind}>
  <EmptyState level={2} {icon} title={trouble.title}>
    <p>{trouble.kind === 'off' && hub.elsewhere ? 'They can be switched on only on the computer Rushes runs on.' : trouble.kind === 'gone' && style ? `Nothing is shared as ${style} right now. Its author may have withdrawn it, or the link has a typing mistake. If you have it, it keeps working.` : trouble.text}</p>
    <div class="acts">
      {#if trouble.kind === 'off' && hub.elsewhere}{:else if trouble.kind === 'off'}<button class="btn primary" onclick={() => hub.turn(true)}>Switch on</button>
      {:else if trouble.kind === 'closed'}<a class="btn" href={FILES_URL} target="_blank" rel="noopener noreferrer">How to send a style as a file<Icon name="external" size={14} /></a>
      {:else if trouble.kind === 'gone' || trouble.kind === 'blocked'}<a class="btn" href="#/styles">See all styles</a>
      {:else if trouble.kind === 'you'}<ToAccount />
      {:else}<button class="btn" onclick={onagain}>Try again</button>{#if style}<a class="btn" href="#/styles">See all styles</a>{/if}{/if}
    </div>
  </EmptyState>
</div>

<style>
  .trouble { min-height: 320px; display: grid; }
  .acts { display: flex; justify-content: center; margin-top: var(--s-6); }
</style>
