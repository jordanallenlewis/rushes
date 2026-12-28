// `rushes doctor` for the first run (#44): what Rushes needs on this computer (ffmpeg, the encoder the render uses, the
// core models) and the optional tools, one row each. Every row that is not ready carries the fix doctor gives for it.
// Pure: GET /api/doctor's data in, rows out.

export interface DoctorAnswer {
  ok: boolean;
  report: Record<string, unknown> | null;
  error: { kind: string; message: string; fix: string } | null;
  warnings: string[];
}

export interface DoctorRow {
  id: string;
  title: string;
  ok: boolean;
  /** Needed for a run (ffmpeg, the core models), or one of the optional tools. */
  needed: boolean;
  detail: string;
  /** What to do; never empty on a row that is not ok. */
  fix: string;
}

const FFMPEG_FIX = 'Install ffmpeg 6 or newer and put it on PATH, then check again.';

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : {});

export function doctorRows(a: DoctorAnswer): DoctorRow[] {
  const r = obj(a.report);
  const tools = obj(obj(r.caps).tools);
  const rows: DoctorRow[] = [];
  const ffmpeg = !!tools.ffmpeg && !!tools.ffprobe;
  const missingTool = a.error?.kind === 'missing_tool' ? a.error : null;
  rows.push({
    id: 'ffmpeg', title: 'ffmpeg and ffprobe', ok: ffmpeg, needed: true,
    detail: ffmpeg ? 'Found.' : missingTool?.message || (!tools.ffmpeg ? 'ffmpeg is not on PATH.' : 'ffprobe is not on PATH.'),
    fix: ffmpeg ? '' : missingTool?.fix || FFMPEG_FIX,
  });
  const encode = String(obj(r.plan)['render/shorts encode'] ?? '');
  rows.push({
    id: 'encoder', title: 'Video encoder', ok: !!encode && ffmpeg, needed: true,
    detail: encode ? `The render uses ${encode}.` : 'Not known until ffmpeg is found.',
    fix: encode && ffmpeg ? '' : FFMPEG_FIX,
  });
  const core = obj(r.core_models);
  const missing = Array.isArray(core.missing) ? (core.missing as unknown[]).map(String) : [];
  rows.push({
    // a video is made without them, in less detail: something to add, never an alarm
    id: 'models', title: 'Models for finer work', ok: !missing.length, needed: false,
    detail: missing.length ? `${missing.length === 1 ? 'One is' : `${missing.length} are`} not here yet (optional).` : 'All there.',
    fix: missing.length ? 'Get them on the Hardware page.' : '',
  });
  for (const [name, v] of Object.entries(obj(r.best_tools))) {
    const t = obj(v);
    const ready = t.ready === true;
    rows.push({ id: `tool:${name}`, title: name, ok: ready, needed: false, detail: ready ? 'Ready.' : 'Not set up (optional).', fix: ready ? '' : String(t.fix || 'See rushes doctor in a terminal.') });
  }
  return rows;
}

/** One line for the top of the result. */
export function doctorLine(rows: DoctorRow[]): string {
  const bad = rows.filter((r) => r.needed && !r.ok).length;
  const optional = rows.filter((r) => !r.needed && !r.ok).length;
  if (bad) return `${bad} thing${bad === 1 ? '' : 's'} to fix before a run.`;
  return optional ? `Ready to run. ${optional} optional tool${optional === 1 ? ' is' : 's are'} not set up.` : 'Ready to run.';
}
