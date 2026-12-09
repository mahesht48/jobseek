import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type AnchorHTMLAttributes, type ButtonHTMLAttributes, type ReactNode } from "react";
import type { Job } from "./api";
import { useToast } from "./toast";

type Variant = "primary" | "secondary" | "ghost" | "danger";

const variants: Record<Variant, string> = {
  primary: "bg-indigo-600 text-white hover:bg-indigo-500 dark:bg-indigo-500 dark:hover:bg-indigo-400",
  secondary:
    "border border-zinc-300 bg-white text-zinc-800 hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800",
  ghost: "text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800",
  danger: "text-rose-700 hover:bg-rose-50 dark:text-rose-300 dark:hover:bg-rose-950",
};

const base =
  "inline-flex items-center justify-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500 disabled:cursor-not-allowed disabled:opacity-60";

/** A link that looks like a button (a <button> inside an <a> is invalid HTML). */
export function LinkButton({
  variant = "secondary",
  className = "",
  ...rest
}: AnchorHTMLAttributes<HTMLAnchorElement> & { variant?: Variant }) {
  return <a {...rest} className={`${base} ${variants[variant]} ${className}`} />;
}

export function Button({
  variant = "secondary",
  busy,
  className = "",
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; busy?: boolean }) {
  return (
    <button
      {...rest}
      disabled={busy || rest.disabled}
      className={`${base} ${variants[variant]} ${className}`}
    >
      {busy && (
        <span className="size-3.5 animate-spin rounded-full border-2 border-current border-r-transparent" aria-hidden />
      )}
      {children}
    </button>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  const toast = useToast();
  return (
    <Button
      variant="secondary"
      className="shrink-0 px-2.5 py-1 text-xs"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setDone(true);
          setTimeout(() => setDone(false), 1500);
        } catch {
          toast("Couldn't copy: select the text and copy it manually", "error");
        }
      }}
    >
      {done ? "Copied" : label}
    </Button>
  );
}

/** A labelled, copyable field: one line (subject) or a block (email body). */
export function CopyField({ label, text, multiline = false }: { label: string; text: string; multiline?: boolean }) {
  return (
    <div>
      <div className="mb-1 flex items-center justify-between gap-2">
        <span className="text-xs font-medium tracking-wide text-zinc-500 uppercase dark:text-zinc-400">{label}</span>
        <CopyButton text={text} />
      </div>
      <div
        className={`rounded-md border border-zinc-200 bg-zinc-50 px-3 py-2 text-sm dark:border-zinc-800 dark:bg-zinc-900 ${
          multiline ? "max-h-80 overflow-y-auto whitespace-pre-wrap" : "truncate"
        }`}
        title={multiline ? undefined : text}
      >
        {text}
      </div>
    </div>
  );
}

export function Card({ title, step, children, aside }: { title: string; step?: number; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900/60">
      <div className="mb-3 flex items-center justify-between gap-3">
        <h3 className="flex items-center gap-2 text-sm font-semibold">
          {step !== undefined && (
            <span className="flex size-5 items-center justify-center rounded-full bg-indigo-100 text-xs text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300">
              {step}
            </span>
          )}
          {title}
        </h3>
        {aside}
      </div>
      <div className="space-y-3">{children}</div>
    </section>
  );
}

export function Chip({ children, tone = "plain" }: { children: ReactNode; tone?: "plain" | "warn" }) {
  return (
    <span
      className={`inline-block rounded-full px-2 py-0.5 text-xs ${
        tone === "warn"
          ? "border border-amber-400 text-amber-700 dark:border-amber-700 dark:text-amber-300"
          : "bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
      }`}
    >
      {children}
    </span>
  );
}

/** Run a per-job action, put the returned job into the cached list, and toast the outcome. */
export function useJobAction<V = number>(fn: (v: V) => Promise<Job>, success: string | ((job: Job) => string)) {
  const qc = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: fn,
    onSuccess: (job) => {
      qc.setQueryData<Job[]>(["jobs"], (old) => old?.map((j) => (j.id === job.id ? job : j)));
      toast(typeof success === "string" ? success : success(job));
    },
    onError: (err: Error) => toast(err.message, "error"),
  });
}
