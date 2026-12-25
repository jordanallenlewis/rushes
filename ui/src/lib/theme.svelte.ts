// Appearance settings: theme (System / Dark / Light), contrast, density and motion. One control for the browser and the
// desktop app, which shows this same page, so neither can drift from the other. Each setting is one attribute on <html>
// that the token stylesheet reads, and one preference (lib/prefs.ts: a cookie, so it survives `rushes serve` starting
// on another port, and localStorage), so `public/theme.js` can put them back before the first paint. "System" is the
// absence of `data-theme`: the stylesheet then follows the OS by itself, live.
import { readPref, writePref } from './prefs';
import { THEMES, type Contrast, type Mode } from './tokens';

export type ThemeSetting = 'system' | Mode;
export type Density = 'compact' | 'comfortable';
export type Motion = 'system' | 'reduce';

export const STORE = { theme: 'rushes.theme', contrast: 'rushes.contrast', density: 'rushes.density', motion: 'rushes.motion' } as const;
const LIGHT = '(prefers-color-scheme: light)';

/** The saved theme; `studio` was the dark theme's name before there was a setting. */
export function parseTheme(saved: string | null): ThemeSetting {
  if (saved === 'studio' || saved === 'dark') return 'dark';
  return saved === 'light' ? 'light' : 'system';
}

/** Text a quarter larger than usual or more is large (public/theme.js does the same before the first paint). */
function noteText(el: HTMLElement): void {
  if ((parseFloat(getComputedStyle(el).fontSize) || 16) >= 20) el.setAttribute('data-text', 'large'); else el.removeAttribute('data-text');
}

class Appearance {
  theme = $state<ThemeSetting>('system');
  contrast = $state<Contrast>('normal');
  density = $state<Density>('compact');
  motion = $state<Motion>('system');
  /** What the OS asks for right now. */
  systemMode = $state<Mode>('dark');
  /** The theme on screen. */
  readonly mode = $derived<Mode>(this.theme === 'system' ? this.systemMode : this.theme);

  /** Read the saved settings, follow the OS and other windows of this app. Returns the cleanup. */
  init(el: HTMLElement = document.documentElement): () => void {
    this.load();
    this.apply(el);
    const off: (() => void)[] = [];
    if (typeof matchMedia === 'function') {
      const mq = matchMedia(LIGHT);
      const onChange = () => {
        this.systemMode = mq.matches ? 'light' : 'dark';
        this.apply(el);
      };
      onChange();
      mq.addEventListener('change', onChange);
      off.push(() => mq.removeEventListener('change', onChange));
    }
    // a settings window of the same app changes the keys: follow it
    const onStorage = (e: StorageEvent) => {
      if (e.key !== null && !(Object.values(STORE) as string[]).includes(e.key)) return;
      this.load();
      this.apply(el);
    };
    window.addEventListener('storage', onStorage);
    off.push(() => window.removeEventListener('storage', onStorage));
    // Large text: the browser's own setting, which the sizes follow by themselves (rem). The page only notes it, so that
    // names may take more lines. Nothing tells a page about the change; the window hears of it soon enough.
    const onText = () => noteText(el);
    onText();
    window.addEventListener('resize', onText);
    window.addEventListener('focus', onText);
    off.push(() => { window.removeEventListener('resize', onText); window.removeEventListener('focus', onText); });
    // A browser counts a clicked text field as :focus-visible. Remember that the last move was the pointer, so app.css
    // can leave the gold ring to the keyboard. Capture: a component may stop the event before it reaches the window.
    let tabbed = false;
    const onPointer = () => { el.dataset.focus = 'pointer'; tabbed = false; panes?.disconnect(); };
    const onKey = (e: KeyboardEvent) => { tabbed = e.key === 'Tab'; if (tabbed) delete el.dataset.focus; };
    // A browser leaves a control where it is as soon as a part of it shows. What Tab reaches comes into view as a whole.
    // It stays in view when its pane gets smaller (a line that appears over a list), until somebody scrolls it away.
    let here: Element | null = null;
    const show = () => here?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    const high = new WeakMap<Element, number>();
    const panes = typeof ResizeObserver === 'function' ? new ResizeObserver((all) => {
      let less = false;
      for (const { target } of all) { less ||= target.clientHeight < (high.get(target) ?? 0); high.set(target, target.clientHeight); }
      if (less && here === document.activeElement) show();
    }) : null;
    const onWheel = () => panes?.disconnect();
    const onFocus = (e: FocusEvent) => {
      panes?.disconnect();
      here = e.target as Element | null;
      if (tabbed) show();
      if (el.dataset.focus === 'pointer' || !panes) return;
      for (let p = here?.parentElement; p; p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p).overflowY)) { high.set(p, p.clientHeight); panes.observe(p); }
    };
    window.addEventListener('pointerdown', onPointer, true);
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('focusin', onFocus);
    window.addEventListener('wheel', onWheel, { capture: true, passive: true });
    off.push(() => {
      window.removeEventListener('pointerdown', onPointer, true);
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('focusin', onFocus);
      window.removeEventListener('wheel', onWheel, true);
      panes?.disconnect();
      delete el.dataset.focus;
    });
    return () => off.forEach((f) => f());
  }

  private load(): void {
    this.theme = parseTheme(readPref(STORE.theme));
    this.contrast = readPref(STORE.contrast) === 'more' ? 'more' : 'normal';
    this.density = readPref(STORE.density) === 'comfortable' ? 'comfortable' : 'compact';
    this.motion = readPref(STORE.motion) === 'reduce' ? 'reduce' : 'system';
  }

  // A default is saved as its own word, not removed: with nothing in the cookie, a choice left in the localStorage of
  // an earlier port would be read again.
  setTheme(v: ThemeSetting): void {
    this.theme = v;
    writePref(STORE.theme, v);
    this.apply();
  }
  setContrast(v: Contrast): void {
    this.contrast = v;
    writePref(STORE.contrast, v);
    this.apply();
  }
  setDensity(v: Density): void {
    this.density = v;
    writePref(STORE.density, v);
    this.apply();
  }
  setMotion(v: Motion): void {
    this.motion = v;
    writePref(STORE.motion, v);
    this.apply();
  }

  /** Put the settings on <html>. A default is the absence of its attribute. */
  apply(el: HTMLElement = document.documentElement): void {
    const set = (name: string, value: string | null) => (value === null ? el.removeAttribute(name) : el.setAttribute(name, value));
    set('data-theme', this.theme === 'system' ? null : this.theme);
    set('data-contrast', this.contrast === 'more' ? 'more' : null);
    set('data-density', this.density === 'comfortable' ? 'comfortable' : null);
    set('data-motion', this.motion === 'reduce' ? 'reduce' : null);
    // An explicit theme also colours the browser's own chrome; with "System" the two media metas that vite-tokens.ts
    // puts in index.html do.
    const doc = el.ownerDocument;
    let meta = doc.querySelector<HTMLMetaElement>('meta[name="theme-color"][data-live]');
    if (this.theme === 'system') meta?.remove();
    else {
      if (!meta) {
        meta = doc.createElement('meta');
        meta.name = 'theme-color';
        meta.dataset.live = '';
        doc.head.prepend(meta); // the first matching meta wins
      }
      meta.content = THEMES[this.theme].bg;
    }
  }
}

export const appearance = new Appearance();
