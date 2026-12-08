import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, type Job, type NewJob } from "./api";
import { Button } from "./ui";

const EMPTY: NewJob = { url: "", description: "", title: "", company: "", location: "" };
const ATS_LINK = /^https?:\/\/(job-)?boards(\.eu)?\.greenhouse\.io\/|^https?:\/\/jobs\.lever\.co\//i;

const input =
  "w-full rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 dark:border-zinc-700 dark:bg-zinc-900";

/** Add a job by hand: paste a link and/or the description. Greenhouse/Lever links are read through
 *  their public APIs; other sites (LinkedIn, Indeed, Naukri...) are never fetched. */
export function AddJobDialog({
  open,
  onClose,
  onAdded,
}: {
  open: boolean;
  onClose: () => void;
  onAdded: (job: Job, existing: boolean, prepare: boolean) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [form, setForm] = useState<NewJob>(EMPTY);
  const [prepareNow, setPrepareNow] = useState(true);
  const add = useMutation({
    mutationFn: api.addJob,
    onSuccess: ({ job, existing }) => {
      onAdded(job, existing, prepareNow && !existing && !job.prepared);
      setForm(EMPTY);
      onClose();
    },
  });

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);

  const set = (k: keyof NewJob) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [k]: e.target.value }));
  const atsLink = ATS_LINK.test(form.url.trim());
  const canSubmit = form.description.trim().length > 0 || form.url.trim().length > 0;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    add.mutate(form);
  };

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      aria-labelledby="add-job-title"
      className="m-auto w-[min(640px,calc(100vw-2rem))] rounded-xl border border-zinc-200 bg-white p-0 text-zinc-900 shadow-xl backdrop:bg-black/40 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-100"
    >
      <form onSubmit={submit} className="space-y-4 p-5">
        <div>
          <h2 id="add-job-title" className="text-base font-semibold">
            Add a job
          </h2>
          <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
            Paste the job description from LinkedIn, Indeed, Naukri or anywhere. Greenhouse and Lever links work on
            their own. Other sites are never read automatically.
          </p>
        </div>

        <label className="block space-y-1">
          <span className="text-sm font-medium">Job link</span>
          <input className={input} type="url" inputMode="url" value={form.url} onChange={set("url")} placeholder="https://www.linkedin.com/jobs/view/…" />
          <span className="block text-xs text-zinc-500">Optional. Kept so you can open it to apply.</span>
        </label>

        <label className="block space-y-1">
          <span className="text-sm font-medium">Job description</span>
          <textarea
            className={`${input} min-h-48 font-mono text-xs leading-relaxed`}
            value={form.description}
            onChange={set("description")}
            placeholder={atsLink ? "Not needed for this link: it will be read from the job board." : "Paste the whole posting: title, responsibilities, requirements."}
          />
        </label>

        <details className="group">
          <summary className="cursor-pointer text-sm font-medium select-none">
            Title, company, location <span className="font-normal text-zinc-500">(optional: read from the description)</span>
          </summary>
          <div className="mt-3 grid gap-3 sm:grid-cols-3">
            <input className={input} value={form.title} onChange={set("title")} placeholder="Job title" aria-label="Job title" />
            <input className={input} value={form.company} onChange={set("company")} placeholder="Company" aria-label="Company" />
            <input className={input} value={form.location} onChange={set("location")} placeholder="Location" aria-label="Location" />
          </div>
        </details>

        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={prepareNow} onChange={(e) => setPrepareNow(e.target.checked)} className="size-4 accent-indigo-600" />
          Score it and prepare the CV and application email right away
        </label>

        {add.isError && (
          <p role="alert" className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:bg-rose-950 dark:text-rose-300">
            {add.error.message}
          </p>
        )}

        <div className="flex justify-end gap-2 border-t border-zinc-200 pt-4 dark:border-zinc-800">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" busy={add.isPending} disabled={!canSubmit}>
            {add.isPending ? "Adding…" : "Add job"}
          </Button>
        </div>
      </form>
    </dialog>
  );
}
