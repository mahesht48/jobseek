// Backend timestamps are UTC ISO strings ending in Z; show them in the browser's local time.

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return "";
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export function relativeDay(iso: string): string {
  const days = Math.round((new Date(iso).getTime() - Date.now()) / 86_400_000);
  if (days === 0) return "today";
  if (days === 1) return "tomorrow";
  if (days === -1) return "yesterday";
  return days > 0 ? `in ${days} days` : `${-days} days ago`;
}

/** "Apply by 30 Nov" / "Closes today" / "Closed 2 Dec" for a YYYY-MM-DD closing date (local day). */
export function closing(applyBy: string): { text: string; urgent: boolean; closed: boolean } {
  const [y, m, d] = applyBy.split("-").map(Number);
  const end = new Date(y, m - 1, d);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.round((end.getTime() - today.getTime()) / 86_400_000);
  const label = end.toLocaleDateString(undefined, { day: "numeric", month: "short" });
  if (days < 0) return { text: `Closed ${label}`, urgent: false, closed: true };
  if (days === 0) return { text: "Closes today", urgent: true, closed: false };
  if (days === 1) return { text: "Closes tomorrow", urgent: true, closed: false };
  return { text: `Apply by ${label}`, urgent: days <= 3, closed: false };
}

/** Green at the auto-prepare score, amber in the "To apply" band, red below it. */
export function scoreTone(score: number | null, t: { min: number; auto: number }): string {
  if (score === null) return "bg-zinc-100 text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400";
  if (score >= t.auto) return "bg-emerald-50 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300";
  if (score >= t.min) return "bg-amber-50 text-amber-700 dark:bg-amber-950 dark:text-amber-300";
  return "bg-rose-50 text-rose-700 dark:bg-rose-950 dark:text-rose-300";
}
