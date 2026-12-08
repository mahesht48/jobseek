import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { AddJobDialog } from "./AddJobDialog";
import { ScanDialog } from "./ScanDialog";
import { api, type Job } from "./api";
import { JobDetail } from "./JobDetail";
import { JobList } from "./JobList";
import { useToast } from "./toast";
import { Button } from "./ui";

type TabKey = "ready" | "followup" | "applied" | "new" | "rejected" | "all";

const TABS: { key: TabKey; label: string; match: (j: Job) => boolean }[] = [
  { key: "ready", label: "To apply", match: (j) => j.stage === "ready" },
  { key: "followup", label: "Follow-ups", match: (j) => j.stage === "followup" },
  { key: "applied", label: "Applied", match: (j) => j.stage === "applied" || j.stage === "followup" },
  { key: "new", label: "Not scored", match: (j) => j.stage === "new" },
  { key: "rejected", label: "Not a fit", match: (j) => j.stage === "rejected" },
  { key: "all", label: "All", match: () => true },
];

export default function App() {
  const qc = useQueryClient();
  const toast = useToast();
  const jobs = useQuery({ queryKey: ["jobs"], queryFn: api.jobs, refetchInterval: 60_000 });
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const thresholds = { min: settings.data?.min_score ?? 60, auto: settings.data?.auto_prepare_score ?? 75 };
  const followupDays = settings.data?.followup_days ?? 3;

  const [tab, setTab] = useState<TabKey | null>(null);
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [showDetail, setShowDetail] = useState(false); // small screens: list or detail
  const [addOpen, setAddOpen] = useState(false);
  const [scanOpen, setScanOpen] = useState(false);
  const [autoPrepareId, setAutoPrepareId] = useState<number | null>(null);

  const onAdded = (job: Job, existing: boolean, prepare: boolean) => {
    qc.setQueryData<Job[]>(["jobs"], (old = []) => [job, ...old.filter((j) => j.id !== job.id)]);
    setQuery("");
    setSelectedId(job.id); // the selection effect moves to the job's tab
    setShowDetail(true);
    if (prepare) setAutoPrepareId(job.id);
    toast(existing ? "You already have this job. Opened it." : prepare ? "Job added. Preparing CV and email…" : "Job added");
  };

  // From "Check a careers page": add to the list but keep the dialog open, so several can be added.
  const onScanAdded = (job: Job, existing: boolean) => {
    qc.setQueryData<Job[]>(["jobs"], (old = []) => [job, ...old.filter((j) => j.id !== job.id)]);
    toast(existing ? `Already in your list: ${job.role}` : `Added to Not scored: ${job.role}`);
  };

  const all = jobs.data ?? [];
  const counts = useMemo(() => Object.fromEntries(TABS.map((t) => [t.key, all.filter(t.match).length])), [all]);

  // First load: open the most useful tab that has something in it.
  const activeTab: TabKey = tab ?? (["followup", "ready", "applied"] as TabKey[]).find((k) => counts[k] > 0) ?? "all";

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const inTab = all.filter(TABS.find((t) => t.key === activeTab)!.match);
    return q ? inTab.filter((j) => `${j.role} ${j.company} ${j.location}`.toLowerCase().includes(q)) : inTab;
  }, [all, activeTab, query]);

  // Keep a valid selection. If an action moved the selected job to another stage (prepared, applied,
  // rejected...), follow it to its new tab instead of jumping to a different job.
  useEffect(() => {
    if (shown.some((j) => j.id === selectedId)) return;
    const moved = all.find((j) => j.id === selectedId);
    if (moved && !query.trim()) {
      setTab(TABS.find((t) => t.key !== "all" && t.match(moved))!.key);
    } else {
      setSelectedId(shown[0]?.id ?? null);
    }
  }, [shown, all, selectedId, query]);
  const selected = all.find((j) => j.id === selectedId) ?? null;

  const refresh = () => qc.invalidateQueries({ queryKey: ["jobs"] });
  const fetchJobs = useMutation({
    mutationFn: api.fetchJobs,
    onSuccess: (r) => {
      toast(`Checked ${r.fetched.toLocaleString()} openings; ${r.new_after_filter} new matches`);
      refresh();
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  const scoreMore = useMutation({
    mutationFn: () => api.scoreMore(5),
    onSuccess: (r) => {
      toast(r.length ? `Scored ${r.length} job${r.length > 1 ? "s" : ""}` : "Nothing left to score");
      refresh();
    },
    onError: (e: Error) => {
      toast(e.message, "error");
      refresh();
    },
  });

  return (
    <div className="mx-auto flex min-h-dvh max-w-7xl flex-col">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
        <div>
          <h1 className="text-base font-semibold">Job Agent</h1>
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            Drafts only. You apply and send everything yourself.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" onClick={() => setAddOpen(true)} title="Paste a job from LinkedIn, Indeed, Naukri or anywhere">
            Add job
          </Button>
          <Button onClick={() => setScanOpen(true)} title="Paste a company's careers page to see its openings">
            Check a careers page
          </Button>
          <Button busy={fetchJobs.isPending} onClick={() => fetchJobs.mutate()} title="Check every job board in companies.json">
            Find new jobs
          </Button>
          <Button
            busy={scoreMore.isPending}
            disabled={!counts.new}
            onClick={() => scoreMore.mutate()}
            title={`Score the next 5 unscored jobs: ${thresholds.auto}+ get a CV and email automatically; ${thresholds.min}-${thresholds.auto - 1} go to To apply`}
          >
            Score 5 more{counts.new ? ` (${counts.new} left)` : ""}
          </Button>
        </div>
      </header>

      <nav className="flex gap-1 overflow-x-auto border-b border-zinc-200 px-2 dark:border-zinc-800" aria-label="Pipeline">
        {TABS.map((t) => {
          const on = t.key === activeTab;
          return (
            <button
              key={t.key}
              onClick={() => {
                setTab(t.key);
                setSelectedId(null); // a tab click starts at the top of that tab
                setShowDetail(false);
              }}
              aria-current={on ? "page" : undefined}
              className={`shrink-0 border-b-2 px-3 py-2.5 text-sm font-medium transition-colors ${
                on
                  ? "border-indigo-600 text-zinc-900 dark:border-indigo-400 dark:text-zinc-100"
                  : "border-transparent text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200"
              }`}
            >
              {t.label}
              <span
                className={`ml-1.5 rounded-full px-1.5 py-0.5 text-xs tabular-nums ${
                  t.key === "followup" && counts.followup
                    ? "bg-indigo-600 text-white dark:bg-indigo-500"
                    : "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300"
                }`}
              >
                {counts[t.key] ?? 0}
              </span>
            </button>
          );
        })}
      </nav>

      {jobs.isPending ? (
        <p className="p-8 text-center text-sm text-zinc-500">Loading…</p>
      ) : jobs.isError ? (
        <div className="p-8 text-center text-sm">
          <p className="text-rose-600">Can't reach the backend: {jobs.error.message}</p>
          <p className="mt-1 text-zinc-500">Start it with: uvicorn app.main:app --port 8000</p>
        </div>
      ) : (
        <div className="grid flex-1 lg:grid-cols-[380px_1fr]">
          <aside
            className={`border-zinc-200 lg:block lg:border-r dark:border-zinc-800 ${showDetail ? "hidden" : "block"}`}
          >
            <div className="p-3">
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search role, company, location"
                aria-label="Search jobs"
                className="w-full rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 dark:border-zinc-700 dark:bg-zinc-900"
              />
            </div>
            <JobList
              jobs={shown}
              selectedId={selectedId}
              thresholds={thresholds}
              onSelect={(id) => {
                setSelectedId(id);
                setShowDetail(true);
              }}
            />
          </aside>

          <main className={`min-w-0 p-4 lg:block lg:p-6 ${showDetail ? "block" : "hidden"}`}>
            <button
              className="mb-3 text-sm text-indigo-600 lg:hidden dark:text-indigo-400"
              onClick={() => setShowDetail(false)}
            >
              ← Back to list
            </button>
            {selected ? (
              <div className="max-w-3xl">
                <JobDetail
                  key={selected.id}
                  job={selected}
                  thresholds={thresholds}
                  followupDays={followupDays}
                  autoPrepare={autoPrepareId === selected.id}
                  onAutoPrepareStarted={() => setAutoPrepareId(null)}
                />
              </div>
            ) : (
              <EmptyState tab={activeTab} hasJobs={all.length > 0} />
            )}
          </main>
        </div>
      )}
      <AddJobDialog open={addOpen} onClose={() => setAddOpen(false)} onAdded={onAdded} />
      <ScanDialog open={scanOpen} onClose={() => setScanOpen(false)} onAdded={onScanAdded} />
    </div>
  );
}

function EmptyState({ tab, hasJobs }: { tab: TabKey; hasJobs: boolean }) {
  const text: Record<TabKey, string> = {
    ready: "Nothing to apply to yet. Press Add job to paste one, or open a job under Not a fit and press Prepare application.",
    followup: "No follow-ups waiting. They appear here a few days after you mark an application applied.",
    applied: "You haven't marked any application as applied yet.",
    new: "Every job has been scored.",
    rejected: "Nothing here.",
    all: hasJobs ? "Select a job." : "No jobs yet. Press Find new jobs.",
  };
  return <p className="py-16 text-center text-sm text-zinc-500">{text[tab]}</p>;
}
