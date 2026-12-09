// Types and calls for the FastAPI backend (app/api.py). Nothing is sent on its own: emails go out only
// from the Send buttons, after the user has checked the recipient, the email and the CV and confirmed.

export type Stage = "new" | "ready" | "applied" | "followup" | "rejected";

export interface EmailDraft {
  to: string | null;
  subject: string;
  body: string;
}

export interface FollowUp {
  due_at: string;
  subject: string;
  body: string | null;
  generated_at: string | null;
  sent_at: string | null;
  to: string | null; // where the application was emailed, else the posting's address (prefill only)
}

export interface Job {
  id: number;
  evaluation_id: number | null;
  company: string;
  role: string;
  location: string;
  posting_url: string | null;
  ats: string;
  source: string;
  discovered_at: string;
  apply_by: string | null; // YYYY-MM-DD closing date, when the listing gives one
  stage: Stage;
  status: string;
  score: number | null;
  missing_skills: string[];
  dealbreakers: string[];
  rationale: string;
  unresolved_fields: string[];
  prepared: boolean;
  resume_url: string | null;
  email: EmailDraft | null;
  applied_at: string | null;
  followup: FollowUp | null;
}

export interface Settings {
  min_score: number;
  auto_prepare_score: number;
  followup_days: number;
  model: string;
  scoring_model: string;
  provider: string;
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON: keep the status text */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

const job = (id: number, action: string, method = "POST") => call<Job>(method, `/api/jobs/${id}/${action}`);

export interface NewJob {
  url: string;
  description: string;
  title: string;
  company: string;
  location: string;
}

export interface ScannedJob {
  title: string;
  location: string;
  url: string;
  company: string;
  description?: string;
  matches: boolean;
}

export interface ScanResult {
  site: string;
  method: string;
  jobs: ScannedJob[];
  total: number;
  matching: number;
}

export const api = {
  jobs: () => call<Job[]>("GET", "/api/jobs"),
  addJob: (body: NewJob) => call<{ job: Job; existing: boolean }>("POST", "/api/jobs", body),
  scanPage: (url: string) => call<ScanResult>("POST", "/api/scan", { url }),
  addScanned: (j: ScannedJob) =>
    call<{ job: Job; existing: boolean }>("POST", "/api/scan/add", {
      url: j.url, description: j.description ?? "", title: j.title, company: j.company, location: j.location,
    }),
  settings: () => call<Settings>("GET", "/api/settings"),
  prepare: (id: number) => job(id, "prepare"),
  markApplied: (id: number) => job(id, "applied"),
  undoApplied: (id: number) => job(id, "applied", "DELETE"),
  reject: (id: number) => job(id, "reject"),
  restore: (id: number) => job(id, "restore"),
  draftFollowup: (id: number) => job(id, "followup"),
  followupSent: (id: number) => job(id, "followup-sent"),
  sendEmail: ({ id, to }: { id: number; to: string }) => call<Job>("POST", `/api/jobs/${id}/send-email`, { to }),
  sendFollowup: ({ id, to }: { id: number; to: string }) => call<Job>("POST", `/api/jobs/${id}/followup/send`, { to }),
  dryRun: (id: number) => call<{ ok: boolean }>("POST", `/api/jobs/${id}/dry-run`),
  fetchJobs: () => call<{ fetched: number; new_after_filter: number }>("POST", "/ingest"),
  scoreMore: (n: number) => call<{ job: string; score: number }[]>("POST", `/evaluate?limit=${n}`),
  runFollowups: () => call<{ drafted: number }>("POST", "/api/followups/run"),
};
