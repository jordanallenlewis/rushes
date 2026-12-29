import type { SetupStorage } from './firstSetup';
import type { Plugin } from './types';

/** An empty list is an explicit choice. Only a fresh draft follows the server's suggestions. */
export function planPlugins(plugins: Plugin[], picks: readonly string[] | undefined, storage: SetupStorage | undefined,
  modelBytes: number, connection: { offline: boolean; metered: boolean }) {
  const models = storage?.disks.find(d => d.label === 'Models');
  const room = new Map<number, number>();
  for (const d of storage?.disks ?? []) {
    if (d.disk != null) room.set(d.disk, Math.min(room.get(d.disk) ?? Infinity, d.free - (d.reserve ?? 0)));
  }
  const used = new Map<number, number>();
  const selected: Plugin[] = [];
  const space = (p: Plugin) => p.temp_bytes + (p.ready ? 0 : p.download_bytes + p.installed_estimate_bytes);
  function reason(p: Plugin) {
    if (!p.setup_eligible || (!p.ready && !p.installable) || p.setup_disk == null || p.setup_available_bytes == null) {
      return p.setup_reason || p.reason || 'This plugin is unavailable on this computer.';
    }
    if (!p.ready && connection.offline) return 'Connect to the internet to install this plugin.';
    if (!p.ready && connection.metered) return 'Waiting for an unmetered connection.';
    if (!p.ready && p.busy) return 'Wait for the current job to finish.';
    // Reserve room for the model plan only on its own disk. Unknown locations may share the plugin disk.
    const other = models?.disk == null || models.disk === p.setup_disk ? modelBytes : 0;
    const available = Math.min(p.setup_available_bytes, room.get(p.setup_disk) ?? Infinity) - other - (used.get(p.setup_disk) ?? 0);
    if (space(p) > available) return 'Free some disk space or choose fewer tools.';
    return '';
  }
  for (const p of plugins) {
    // Models may displace a large suggestion and leave room for a smaller plugin.
    // A personal copy still requires an explicit choice before installing another.
    const suggested = p.setup_suggested || (p.setup_eligible && !p.personal);
    const wanted = picks ? picks.includes(p.id) : suggested;
    if (!wanted || p.setup_disk == null || reason(p)) continue;
    selected.push(p);
    used.set(p.setup_disk, (used.get(p.setup_disk) ?? 0) + space(p));
  }
  const rows = plugins.map(plugin => {
    const checked = selected.includes(plugin);
    return { plugin, checked, blocked: checked ? '' : reason(plugin) };
  });
  const pending = selected.filter(p => !p.ready);
  return {
    rows, pending, ids: selected.map(p => p.id),
    bytes: pending.reduce((n, p) => n + p.download_bytes, 0),
  };
}

export type PluginPlan = ReturnType<typeof planPlugins>;
