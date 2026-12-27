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

// Paint the frame immediately. Settings and the project load independently.
mount(App, { target: document.getElementById('app')! });
void stageDevices.connect(app.client);
void profileStore.connect(app.client);
void sayShown(app.client);
