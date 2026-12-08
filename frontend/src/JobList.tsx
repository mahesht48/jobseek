import type { Job } from "./api";
import { closing, relativeDay, scoreTone, shortDate } from "./format";

function statusLine(j: Job): { text: string; tone: string } {
  switch (j.stage) {
    case "followup":
      return { text: "Follow-up ready to send", tone: "text-indigo-600 dark:text-indigo-400" };
    case "applied":
      if (j.followup?.sent_at) return { text: `Followed up ${shortDate(j.followup.sent_at)}`, tone: "text-zinc-500" };
      return { text: `Applied ${shortDate(j.applied_at)}`, tone: "text-emerald-700 dark:text-emerald-400" };
    case "ready":
      return j.prepared
        ? { text: "CV and email ready", tone: "text-emerald-700 dark:text-emerald-400" }
        : { text: "Needs preparing", tone: "text-amber-700 dark:text-amber-400" };
    case "rejected":
      return { text: "Not a fit", tone: "text-zinc-500" };
    default:
      return { text: `Found ${relativeDay(j.discovered_at)}`, tone: "text-zinc-500" };
  }
}

export function JobList({
  jobs,
  selectedId,
  onSelect,
  thresholds,
}: {
  jobs: Job[];
  selectedId: number | null;
  onSelect: (id: number) => void;
  thresholds: { min: number; auto: number };
}) {
  if (!jobs.length) {
    return <p className="px-4 py-12 text-center text-sm text-zinc-500">Nothing here.</p>;
  }
  return (
    <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
      {jobs.map((j) => {
        const s = statusLine(j);
        const active = j.id === selectedId;
        return (
          <li key={j.id}>
            <button
              onClick={() => onSelect(j.id)}
              aria-current={active ? "true" : undefined}
              className={`flex w-full items-start gap-3 px-4 py-3 text-left transition-colors ${
                active ? "bg-indigo-50 dark:bg-indigo-950/40" : "hover:bg-zinc-100 dark:hover:bg-zinc-900"
              }`}
            >
              <span
                className={`mt-0.5 flex h-7 w-9 shrink-0 items-center justify-center rounded-md text-sm font-semibold tabular-nums ${scoreTone(j.score, thresholds)}`}
                title="Match score"
              >
                {j.score ?? "–"}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium">{j.role}</span>
                <span className="block truncate text-xs text-zinc-500 dark:text-zinc-400">
                  {j.company}
                  {j.location && ` · ${j.location}`}
                </span>
                <span className="mt-0.5 flex flex-wrap gap-x-2 text-xs">
                  <span className={s.tone}>{s.text}</span>
                  {j.apply_by && !j.applied_at && (() => {
                    const c = closing(j.apply_by);
                    return (
                      <span className={c.urgent ? "font-medium text-rose-600 dark:text-rose-400" : "text-zinc-500 dark:text-zinc-400"}>
                        {c.text}
                      </span>
                    );
                  })()}
                </span>
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
