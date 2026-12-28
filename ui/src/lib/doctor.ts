export interface DoctorAnswer {
  ok: boolean;
  report: Record<string, unknown> | null;
  error: { kind: string; message: string; fix: string } | null;
  warnings: string[];
}
