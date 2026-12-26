import 'virtual:tokens.css';
import './app.css';
import { mount } from 'svelte';
import App from './App.svelte';
import { appearance } from './lib/theme.svelte';
import { app } from './lib/app.svelte';
import { sayShown } from './lib/shown';
import { stageDevices } from './lib/stageDevices.svelte';
import { profileStore } from './lib/profiles.svelte';

appearance.init();

// The saved choices come first, so the first screen shows them; a server that does not answer never leaves it blank.
const choices = Promise.all([stageDevices.connect(app.client), profileStore.connect(app.client)]);
// Beside #app, which stays empty until the studio is drawn (shown.ts): the desktop app goes by that.
const starting = Object.assign(document.createElement('p'), { className: 'starting', role: 'status', textContent: 'Rushes is starting' });
const late = setTimeout(() => document.body.append(starting), 500);
const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));
// The two fonts come with the first picture: a line of text that gets its font later moves (#1094).
const fonts = document.fonts ? Promise.all(['Inter Variable', 'JetBrains Mono Variable'].map((name) => document.fonts.load(`12px "${name}"`))).catch(() => undefined) : undefined;
void Promise.all([Promise.race([choices, wait(3000)]), Promise.race([fonts, wait(1500)])]).then(() => {
  clearTimeout(late);
  starting.remove();
  mount(App, { target: document.getElementById('app')! });
  void sayShown(app.client);
});
