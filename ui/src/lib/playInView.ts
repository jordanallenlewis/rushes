import { reducedMotion } from './motion';

/** Silent previews follow the user's motion setting until they choose Play or Pause. */
export function playInView(movie: HTMLVideoElement, requested?: boolean) {
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  let visible = false;

  function sync() {
    if (!visible || document.hidden || !(requested ?? !reducedMotion())) {
      movie.pause();
      return;
    }
    movie.muted = true;
    // The poster stays in place if autoplay or the video codec is unavailable.
    void movie.play().catch(() => {});
  }

  const observer = new IntersectionObserver(entries => {
    visible = entries[entries.length - 1].isIntersecting;
    sync();
  });
  observer.observe(movie);
  document.addEventListener('visibilitychange', sync);
  motion.addEventListener('change', sync);
  const settings = new MutationObserver(sync);
  settings.observe(document.documentElement, { attributes: true, attributeFilter: ['data-motion'] });

  return {
    update(next?: boolean) {
      requested = next;
      sync();
    },
    destroy() {
      observer.disconnect();
      settings.disconnect();
      motion.removeEventListener('change', sync);
      document.removeEventListener('visibilitychange', sync);
      movie.pause();
    },
  };
}
