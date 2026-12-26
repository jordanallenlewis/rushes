// Which tool and which editing skills did each job of an edit, or why not. Pure: out/features.json ``tools`` and
// out/qa.json ``ai_jobs`` in, rows out.

export interface ToolRow { job: string; best: string; used: string | null; status: string; why: string; fix: string; ready: boolean; version?: string | null; chosen?: boolean }
export interface Skill { name: string; form: string; reason?: string; sha256: string; short_sha256?: string; full_sha256?: string }
export interface JobAttempt { job: string; service?: string; model?: string | null; version?: string | null; outcome?: string; skills?: Skill[] }

export type Tone = 'first' | 'chosen' | 'second' | 'none';
export interface ToolJob { job: string; tool: string; version: string; tone: Tone; why: string; fix: string; missing: boolean; needs: boolean }
export interface SkillJob { job: string; by: string; form: string; skills: { name: string; version: string }[]; stopped: boolean; rules: boolean }

// ``missing``: a press on Install gets it. ``needs``: it asks for a look; a tool this computer cannot run does not.
/** ``INSTALL`` of rushes.toolreport: the step that installs every first choice this computer can run. */
export const INSTALL = 'rushes tools install best';
/** One press on Install gets it; any other fix is the person's own to do. */
export const byInstaller = (fix: string) => /^rushes (tools install|models fetch)(?!.*\(requires)/.test(fix);

const JOB_NAMES: Record<string, string> = {
  plan: 'Content plan', retakes: 'Best takes', package: 'Titles and description', shorts: 'Shorts picks',
  ideas: 'Cards and B-roll ideas', concept: 'Thumbnail concepts', judge: 'Thumbnail judging',
  copilot: 'Edit brief and direction', critic: 'Co-pilot draft critic', storyboard: 'Storyboard',
  notes: 'Review and style notes', review: 'Draft review', agent: 'Agent program',
};
const USED = new Set(['accepted', 'sent', 'replayed']);
const upper = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** The best tool, or another one that the person asked for. */
export const quiet = (t: ToolJob) => t.tone === 'first' || t.tone === 'chosen';

/** The jobs that had something to do: second choices first, because they need a look. */
export function toolJobs(rows: ToolRow[] | null = []): ToolJob[] {
  return (rows ?? [])
    .filter((r) => r.status === 'best' || r.status === 'fallback')
    .map((r) => ({ r, missing: r.status === 'fallback' && !r.chosen && !r.ready && byInstaller(r.fix) }))
    .map(({ r, missing }): ToolJob => ({
      job: upper(r.job), tool: r.used ?? 'Not done', version: r.version ?? '',
      tone: r.status === 'best' ? 'first' : r.chosen ? 'chosen' : r.used ? 'second' : 'none',
      why: r.status === 'best' ? '' : r.chosen ? 'Chosen in your settings' : r.why || `${r.best} was not used`,
      fix: r.status === 'best' || r.chosen ? '' : r.fix, missing,
      needs: r.status === 'fallback' && !r.chosen && (r.ready || missing || !r.used),
    }))
    .sort((a, b) => Number(quiet(a)) - Number(quiet(b)));
}

/** One row per AI job: the last answer that went into the edit, or that the job stopped, or that the rules did it. */
export function skillJobs(rows: JobAttempt[] = []): SkillJob[] {
  const last = new Map<string, JobAttempt>();
  for (const row of rows) {
    const used = USED.has(row.outcome ?? 'sent') && !!row.skills?.some((k) => k.form !== 'none');
    const without = row.outcome === 'stopped' || (row.outcome === 'fallback' && row.service === 'rules');
    if (used || (without && !last.has(row.job)) || (!row.outcome && row.skills?.length)) last.set(row.job, row);
  }
  return [...last.values()].map((row) => {
    const given = (row.skills ?? []).filter((k) => k.form !== 'none');
    return {
      job: JOB_NAMES[row.job] ?? upper(row.job),
      by: row.outcome === 'fallback' ? '' : [row.model || row.service, row.model && row.service !== row.model ? row.service : ''].filter(Boolean).join(', '),
      form: given.some((k) => k.form === 'short') ? 'short form' : given.length ? 'in full' : '',
      skills: given.map((k) => {
        const hash = k.form === 'short' ? k.short_sha256 : k.form === 'full' ? k.full_sha256 : undefined;
        return { name: k.name.replaceAll('-', ' '), version: (hash || k.sha256).slice(0, 8) };
      }),
      stopped: row.outcome !== 'fallback' && !given.length,
      rules: row.outcome === 'fallback',
    };
  });
}
