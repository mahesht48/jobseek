import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, type Job, type ScannedJob } from "./api";
import { Button } from "./ui";

const input =
  "w-full rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 dark:border-zinc-700 dark:bg-zinc-900";

const METHOD: Record<string, string> = {
  greenhouse: "Greenhouse job board",
  lever: "Lever job board",
  ashby: "Ashby job board",
  workable: "Workable job board",
  smartrecruiters: "SmartRecruiters job board",
  successfactors: "the site's job search",
  "structured data": "job data published on the page",
  "page text (AI)": "the page text, read by AI",
};

/** Paste a company's careers page: list its openings, mark the ones matching your titles and cities,
 *  and add the ones you want. LinkedIn/Naukri/Indeed and sites that block bots are refused with a reason. */
export function ScanDialog({
  open,
  onClose,
  onAdded,
}: {
  open: boolean;
  onClose: () => void;
  onAdded: (job: Job, existing: boolean) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [url, setUrl] = useState("");
  const [onlyMatches, setOnlyMatches] = useState(true);
  const [added, setAdded] = useState<Record<string, "adding" | "added" | string>>({});
  const scan = useMutation({ mutationFn: api.scanPage, onMutate: () => setAdded({}) });

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);

  const key = (j: ScannedJob) => `${j.url}#${j.title}`;
  const add = async (j: ScannedJob) => {
    setAdded((a) => ({ ...a, [key(j)]: "adding" }));
    try {
      const { job, existing } = await api.addScanned(j);
      setAdded((a) => ({ ...a, [key(j)]: "added" }));
      onAdded(job, existing);
    } catch (e) {
      setAdded((a) => ({ ...a, [key(j)]: (e as Error).message }));
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (url.trim()) scan.mutate(url.trim());
  };

  const result = scan.data;
  const shown = result ? result.jobs.filter((j) => !onlyMatches || j.matches) : [];

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      aria-labelledby="scan-title"
      className="m-auto w-[min(820px,calc(100vw-2rem))] rounded-xl border border-zinc-200 bg-white p-0 text-zinc-900 shadow-xl backdrop:bg-black/40 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100"
    >
      <div className="space-y-4 p-5">
        <div>
          <h2 id="scan-title" className="text-base font-semibold">
            Check a careers page
          </h2>
          <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
            Paste a company's careers or job-search link (for example careers.ey.com search results, a Greenhouse or
            Lever board, or a company's "join us" page). LinkedIn, Naukri and Indeed are never read, and sites that
            block automated reading are skipped with a reason.
          </p>
        </div>

        <form onSubmit={submit} className="flex gap-2">
          <input
            className={input}
            type="url"
            inputMode="url"
            required
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://careers.example.com/jobs"
            aria-label="Careers page link"
          />
          <Button type="submit" variant="primary" busy={scan.isPending} className="shrink-0">
            {scan.isPending ? "Checking…" : "Check"}
          </Button>
        </form>

        {scan.isPending && (
          <p className="text-sm text-zinc-500">Reading the page politely (a few seconds, up to a minute for big sites)…</p>
        )}
        {scan.isError && (
          <p role="alert" className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:bg-rose-950 dark:text-rose-300">
            {scan.error.message}
          </p>
        )}

        {result && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <p>
                <span className="font-medium">{result.site}</span>: {result.total} opening{result.total === 1 ? "" : "s"},{" "}
                <span className="font-medium text-emerald-700 dark:text-emerald-400">{result.matching} match your titles and cities</span>
                <span className="text-zinc-500"> · read from {METHOD[result.method] ?? result.method}</span>
              </p>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={onlyMatches} onChange={(e) => setOnlyMatches(e.target.checked)} className="size-4 accent-indigo-600" />
                Only matches
              </label>
            </div>

            {shown.length === 0 ? (
              <p className="rounded-md bg-zinc-100 px-3 py-2 text-sm text-zinc-600 dark:bg-zinc-900 dark:text-zinc-300">
                {result.total === 0 ? "No openings found on this page." : "None match your titles and cities. Untick “Only matches” to see all."}
              </p>
            ) : (
              <ul className="max-h-[50vh] divide-y divide-zinc-200 overflow-y-auto rounded-lg border border-zinc-200 dark:divide-zinc-800 dark:border-zinc-800">
                {shown.map((j) => {
                  const state = added[key(j)];
                  return (
                    <li key={key(j)} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="truncate text-sm font-medium" title={j.title}>{j.title}</span>
                          {j.matches && (
                            <span className="shrink-0 rounded-full bg-emerald-100 px-2 py-0.5 text-xs text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">
                              Matches you
                            </span>
                          )}
                        </div>
                        <div className="truncate text-xs text-zinc-500">
                          {j.company}{j.location && ` · ${j.location}`}
                        </div>
                        {state && state !== "adding" && state !== "added" && (
                          <div role="alert" className="text-xs text-rose-600 dark:text-rose-400">{state}</div>
                        )}
                      </div>
                      <a className="text-sm text-indigo-600 hover:underline dark:text-indigo-400" href={j.url} target="_blank" rel="noopener noreferrer">
                        Open ↗
                      </a>
                      <Button
                        className="text-xs"
                        variant={state === "added" ? "ghost" : "secondary"}
                        busy={state === "adding"}
                        disabled={state === "added"}
                        onClick={() => add(j)}
                        title="Add to Not scored; then score it or prepare the CV from the job's page"
                      >
                        {state === "added" ? "Added ✓" : state === "adding" ? "Adding…" : "Add"}
                      </Button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        )}

        <div className="flex justify-end border-t border-zinc-200 pt-4 dark:border-zinc-800">
          <Button type="button" variant="ghost" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </dialog>
  );
}
