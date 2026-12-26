import '@testing-library/jest-dom/vitest';
import { afterEach } from 'vitest';

// Each test is a new browser tab: what one leaves in the tab's own storage is not there for the next.
afterEach(() => {
  if (typeof sessionStorage === 'undefined') return;
  sessionStorage.clear();
  for (const key of Object.keys(localStorage)) if (key.startsWith('rushes.waiting.')) localStorage.removeItem(key);
});

// jsdom has no Web Animations: Svelte's transitions (a popover's enter and exit) call element.animate. An animation
// here ends at once.
if (typeof Element !== 'undefined' && !Element.prototype.animate) {
  Element.prototype.animate = function animate() {
    const a = { onfinish: null as null | (() => void), cancel() {}, finish() {}, currentTime: 0, startTime: 0, finished: Promise.resolve() };
    queueMicrotask(() => a.onfinish?.());
    return a as unknown as Animation;
  };
  Element.prototype.getAnimations = () => [];
}
