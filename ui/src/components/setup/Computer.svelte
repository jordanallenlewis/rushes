<script lang="ts">
  import coast from '../../tastes/coast.webp';
  import train from '../../tastes/train.webp';
  let { name, description, paired = false }: { name: string; description: string; paired?: boolean } = $props();
</script>

<div class="computer">
  <div class="display" aria-hidden="true">
    <img src={paired ? train : coast} alt="" />
  </div>
  <h3 dir="auto">{name}</h3>
  <p>{description}</p>
</div>

<style>
  .computer { flex: 1 1 228px; text-align: center; max-width: 382px; min-width: 0; }
  .display {
    position: relative; width: min(78%, 256px); margin: 0 auto var(--s-11); padding: var(--s-3);
    border: 1px solid var(--c-line-strong); border-radius: var(--r-md); background: var(--c-bg);
    box-shadow: var(--e-pop);
  }
  img { display: block; width: 100%; aspect-ratio: 16/9; border-radius: var(--r-xs); }
  .display::before, .display::after { content: ''; position: absolute; left: 50%; transform: translateX(-50%); }
  .display::before { top: 100%; height: 18%; width: 20%; background: linear-gradient(var(--c-line), var(--c-muted)); clip-path: polygon(12% 0, 88% 0, 100% 100%, 0 100%); }
  .display::after { top: 118%; width: 36%; height: 3px; background: var(--c-muted); border-radius: var(--r-sm); }
  h3 { font-size: var(--fs-xl); }
  p { color: var(--c-muted); margin-top: var(--s-3); }
  @media (max-width: 560px) {
    .computer { flex-basis: 40%; }
    .display { width: min(90%, 224px); margin-bottom: var(--s-10); }
    p { font-size: var(--fs-sm); }
  }
</style>
