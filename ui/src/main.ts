import 'virtual:tokens.css';
import './app.css';
import { mount } from 'svelte';
import App from './App.svelte';
import { appearance } from './lib/theme.svelte';

appearance.init();

mount(App, { target: document.getElementById('app')! });
