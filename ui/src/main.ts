import 'virtual:tokens.css';
import './app.css';
import { mount } from 'svelte';
import App from './App.svelte';
import { appearance } from './lib/theme.svelte';
import { app } from './lib/app.svelte';
import { fonts } from './lib/fonts.svelte';
import { sayShown } from './lib/shown';
import { stageDevices } from './lib/stageDevices.svelte';
import { profileStore } from './lib/profiles.svelte';

appearance.init();
fonts.load();
// The frame of the page is drawn at once and waits for nobody; what the server knows fills in as it comes.
mount(App, { target: document.getElementById('app')! });
void stageDevices.connect(app.client);
void profileStore.connect(app.client);
void sayShown(app.client);
