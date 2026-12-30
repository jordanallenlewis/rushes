import { products } from './logos';
import type { Plugin } from './types';

// The same closed list as rushes.plugin_catalogue.JOBS. A saved decision may name only one of these.
const ids = ['graphics/cinetic', 'graphics/hyperframes', 'graphics/bloodshot'] as const;
export const pluginNames: ReadonlyMap<string, string> = new Map(ids.map(id => [id, products[id].name]));

const systems: Record<string, string> = {
  'linux-x64': 'Linux x64', 'win-x64': 'Windows x64', 'darwin-arm64': 'Mac with Apple silicon',
};

export function pluginSystems(plugin: Plugin): string {
  return plugin.systems.map(s => {
    if (s === 'darwin-arm64' && plugin.id !== 'graphics/bloodshot') {
      const minimum = plugin.id === 'graphics/cinetic' ? 11 : 13;
      return `${systems[s]} (macOS ${minimum} or newer)`;
    }
    return systems[s] ?? s;
  }).join(', ');
}

export function layerOrder(order: unknown): string {
  return typeof order === 'string' && /^[123]{3}$/.test(order)
    ? `Front to back · ${order.split('').join(', ')}` : 'Three layers in 3D';
}
