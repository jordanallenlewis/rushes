import 'virtual:tokens.css';
import './app.css';
import { mount } from 'svelte';
import App from './App.svelte';
import { appearance } from './lib/theme.svelte';
import { app } from './lib/app.svelte';
import { watchTab } from './lib/kept';
import { sayShown } from './lib/shown';
import { stageDevices } from './lib/stageDevices.svelte';
import { profileStore } from './lib/profiles.svelte';

appearance.init();

// The saved choices come first, so the first screen shows them; a server that does not answer never leaves it blank.
const choices = Promise.all([watchTab(), stageDevices.connect(app.client), profileStore.connect(app.client)]);
void Promise.race([choices, new Promise((done) => setTimeout(done, 3000))]).then(() => {
  mount(App, { target: document.getElementById('app')! });
  void sayShown(app.client);
});
