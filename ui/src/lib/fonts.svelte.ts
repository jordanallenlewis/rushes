/** Whether the two fonts are there (or took too long): a line of text that gets its font later moves (#1094), so the
 * first list waits for them behind its grey shapes. The frame of the page never does. */
class Fonts {
  ready = $state(typeof document === 'undefined' || !document.fonts?.load);
  load(most = 1500): void {
    if (this.ready) return;
    const done = () => { this.ready = true; };
    setTimeout(done, most);
    Promise.all(['Inter Variable', 'JetBrains Mono Variable'].map((name) => document.fonts.load(`12px "${name}"`))).then(done, done);
  }
}
export const fonts = new Fonts();
