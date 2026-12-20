// Light or dark: the system's setting until the user picks one. One control for the browser and the desktop app, which
// shows this same page, so neither can drift from the other.
import { readPref, writePref } from './prefs';
import { applyTheme, THEMES, type ThemeName } from './tokens';

export const THEME_CHOICES = [
  { id: 'system', label: 'Same as the system' },
  { id: 'light', label: 'Light' },
  { id: 'dark', label: 'Dark' },
] as const;
export type ThemeChoice = (typeof THEME_CHOICES)[number]['id'];

const KEY = 'rushes.theme';

/** The stored word as a choice. `studio` is the dark theme's name in tokens.ts, which older builds stored. */
export function themeChoice(stored: string | null): ThemeChoice {
  if (stored === 'studio') return 'dark';
  return THEME_CHOICES.some((c) => c.id === stored) ? (stored as ThemeChoice) : 'system';
}

export function themeFor(choice: ThemeChoice, systemLight: boolean): ThemeName {
  if (choice === 'system') return systemLight ? 'light' : 'studio';
  return choice === 'light' ? 'light' : 'studio';
}

class ThemeState {
  choice = $state<ThemeChoice>('system');
  private light: MediaQueryList | null = null;

  /** Apply the stored choice and follow the system while the choice is `system`. Called once, before the first paint. */
  start(): void {
    this.choice = themeChoice(readPref(KEY));
    this.light = typeof matchMedia === 'function' ? matchMedia('(prefers-color-scheme: light)') : null;
    this.light?.addEventListener('change', () => this.apply());
    this.apply();
  }
  set(choice: ThemeChoice): void {
    this.choice = choice;
    writePref(KEY, choice);
    this.apply();
  }
  private apply(): void {
    const name = themeFor(this.choice, this.light?.matches ?? false);
    applyTheme(name);
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', THEMES[name].bg); // the browser's own bars
  }
}
export const theme = new ThemeState();
