import '@testing-library/jest-dom/vitest';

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
