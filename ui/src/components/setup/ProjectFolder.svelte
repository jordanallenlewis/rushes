<script lang="ts">
  import coast from '../../tastes/coast.webp';
  import train from '../../tastes/train.webp';
  let { path, free }: { path: string; free: string } = $props();
</script>

<div class="folder" aria-hidden="true">
  <img src={train} alt="" /><img src={coast} alt="" />
</div>
<div class="path"><strong dir="auto">{path}</strong>{#if free}<span>{free} free</span>{/if}</div>

<style>
  .folder {
    position: relative; width: 176px; height: 116px; margin: 60px auto var(--s-8);
    border-radius: var(--r-lg); background: linear-gradient(var(--c-faint), var(--c-line-strong)); box-shadow: var(--e-dialog);
  }
  .folder::before, .folder::after { content: ''; position: absolute; left: 0; }
  .folder::before { background: var(--c-faint); width: 50%; top: -12px; height: 24px; border-radius: var(--r-md); clip-path: polygon(0 0, 76% 0, 100% 65%, 100% 100%, 0 100%); }
  .folder::after {
    inset: 24px -3px 0; border-radius: var(--r-lg); transform: perspective(250px) rotateX(-9deg);
    background: linear-gradient(165deg, var(--c-muted), var(--c-line-strong));
    box-shadow: inset 0 1px 1px var(--c-text), var(--e-pop);
  }
  img { position: absolute; width: 84%; left: 5%; top: -18%; border: 3px solid var(--c-text); border-radius: var(--r-sm); transform: rotate(-9deg); }
  img + img { left: 13%; top: -9%; transform: rotate(7deg); }
  .path { display: grid; gap: var(--s-2); text-align: center; margin-bottom: var(--s-6); }
  strong { font-size: var(--fs-xl); user-select: text; }
  span { color: var(--c-muted); }
</style>
