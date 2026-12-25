// Svelte transitions that use the motion tokens: a popover, menu or dialog fades in and rises 4 px from 98%, and its
// exit is the same in reverse and shorter. Both are off when the user asks for less motion (the OS or the setting).
import { scale } from './tokens';

/** How large the text is that somebody set in the browser: 1 is the usual 16 px, 2 twice that. */
export const textScale = (): number => (typeof document === 'undefined' ? 1 : (parseFloat(getComputedStyle(document.documentElement).fontSize) || 16) / 16);

const ms = (v: string) => Number(v.replace('ms', ''));
const bezier = (v: string) => v.replace(/^cubic-bezier\(|\)$/g, '').split(',').map(Number) as [number, number, number, number];

/** A cubic-bezier easing as a function of time (Newton steps on x, as browsers do). */
export function cubicBezier(x1: number, y1: number, x2: number, y2: number): (t: number) => number {
  const at = (a: number, b: number, t: number) => 3 * a * (1 - t) ** 2 * t + 3 * b * (1 - t) * t ** 2 + t ** 3;
  const slope = (a: number, b: number, t: number) => 3 * a * (1 - t) ** 2 + 6 * (b - a) * (1 - t) * t + 3 * (1 - b) * t ** 2;
  return (x) => {
    if (x <= 0 || x >= 1) return Math.min(1, Math.max(0, x));
    let t = x;
    for (let i = 0; i < 6; i++) {
      const d = slope(x1, x2, t);
      if (Math.abs(d) < 1e-6) break;
      t -= (at(x1, x2, t) - x) / d;
    }
    return at(y1, y2, Math.min(1, Math.max(0, t)));
  };
}

export function reducedMotion(): boolean {
  if (typeof document !== 'undefined' && document.documentElement.dataset.motion === 'reduce') return true;
  return typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
}

const css = (t: number) => `opacity: ${t}; transform: translateY(${(1 - t) * 4}px) scale(${0.98 + 0.02 * t})`;

/** Enter: 180 ms. */
export function popIn(_node: Element) {
  return { duration: reducedMotion() ? 0 : ms(scale.motion.base), easing: cubicBezier(...bezier(scale.ease.std)), css };
}
/** Exit: 120 ms, always shorter than the enter. */
export function popOut(_node: Element) {
  return { duration: reducedMotion() ? 0 : ms(scale.motion.exit), easing: cubicBezier(...bezier(scale.ease.exit)), css };
}
