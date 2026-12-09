import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, type Job } from "./api";
import { closing, relativeDay, scoreTone, shortDate } from "./format";
import { useToast } from "./toast";
import { Button, Card, Chip, CopyButton, CopyField, LinkButton, useJobAction } from "./ui";

const SITE_NAMES: Record<string, string> = {
  linkedin: "LinkedIn", indeed: "Indeed", naukri: "Naukri", glassdoor: "Glassdoor", instahyre: "Instahyre",
  wellfound: "Wellfound", infopark: "Infopark", ulcyberpark: "UL CyberPark", technopark: "Technopark",
  ashby: "Ashby", smartrecruiters: "SmartRecruiters", workable: "Workable", zohorecruit: "Zoho Recruit", careers: "Company careers page", amazon: "Amazon", bayt: "Bayt", gulftalent: "GulfTalent", naukrigulf: "NaukriGulf", dubizzle: "Dubizzle",
};

const EMAIL = /^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]{2,}$/;

/** The address an email will go to: prefilled from the posting, always editable and checked before Send. */
function RecipientField({ value, onChange, hint }: { value: string; onChange: (v: string) => void; hint: string }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium tracking-wide text-zinc-500 uppercase dark:text-zinc-400">To</span>
      <input
        type="email"
        inputMode="email"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={hint}
        className="w-full rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 dark:border-zinc-700 dark:bg-zinc-900"
      />
    </label>
  );
}

export function JobDetail({
  job,
  thresholds,
  followupDays,
  autoPrepare = false,
  onAutoPrepareStarted,
}: {
  job: Job;
  thresholds: { min: number; auto: number };
  followupDays: number;
  autoPrepare?: boolean;
  onAutoPrepareStarted?: () => void;
}) {
  const prepare = useJobAction(api.prepare, "CV and application email ready");
  // Right after "Add job": start preparing once (the ref guards against React's dev double-run).
  const started = useRef(false);
  useEffect(() => {
    if (autoPrepare && !started.current && !job.prepared) {
      started.current = true;
      prepare.mutate(job.id);
      onAutoPrepareStarted?.();
    }
  }, [autoPrepare, job.id, job.prepared, prepare, onAutoPrepareStarted]);
  const applied = useJobAction(api.markApplied, `Marked applied. A follow-up will be drafted in ${followupDays} days.`);
  const undo = useJobAction(api.undoApplied, "Moved back to To apply");
  const reject = useJobAction(api.reject, "Moved to Not a fit");
  const restore = useJobAction(api.restore, "Moved back to To apply");
  const draftFollowup = useJobAction(api.draftFollowup, "Follow-up drafted");
  const followupSent = useJobAction(api.followupSent, "Follow-up marked sent");
  const sendEmail = useJobAction(api.sendEmail, (j) => `Sent. ${j.company} marked applied; a copy is in Gmail Sent.`);
  const sendFollowup = useJobAction(api.sendFollowup, "Follow-up sent from your Gmail");
  // Recipients start from what the posting (or the earlier application) gives, and reset when another job opens.
  const [to, setTo] = useState(job.email?.to ?? "");
  const [fuTo, setFuTo] = useState(job.followup?.to ?? "");
  useEffect(() => {
    setTo(job.email?.to ?? "");
    setFuTo(job.followup?.to ?? "");
  }, [job.id, job.email?.to, job.followup?.to]);
  const confirmSend = (what: string, address: string) => {
    const closed = job.apply_by && !job.applied_at && closing(job.apply_by).closed
      ? `\n\nNote: this listing's closing date (${shortDate(job.apply_by)}) has passed.` : "";
    return window.confirm(`Send ${what} to ${address.trim()}?${closed}\n\nIt goes out from your Gmail now and can't be taken back.`);
  };
  const toast = useToast();
  const dryRun = useMutation({
    mutationFn: api.dryRun,
    onSuccess: () => toast("Form filler opened in a browser window (dry run: it never submits)"),
    onError: (e: Error) => toast(e.message, "error"),
  });

  const fu = job.followup;
  const isApplied = job.stage === "applied" || job.stage === "followup";

  return (
    <article className="space-y-4">
      <header className="flex items-start gap-4">
        <div
          className={`flex size-14 shrink-0 flex-col items-center justify-center rounded-lg ${scoreTone(job.score, thresholds)}`}
          title="Match score"
        >
          <span className="text-xl leading-none font-bold tabular-nums">{job.score ?? "–"}</span>
          <span className="mt-1 text-[10px] tracking-wide uppercase opacity-80">score</span>
        </div>
        <div className="min-w-0">
          <h2 className="text-lg leading-snug font-semibold">{job.role}</h2>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">
            {job.company}
            {job.location && ` · ${job.location}`}
            {job.source === "manual" && ` · Added by you${SITE_NAMES[job.ats] ? ` from ${SITE_NAMES[job.ats]}` : ""}`}
            {job.source !== "manual" && SITE_NAMES[job.source] && ` · via ${SITE_NAMES[job.source]}`}
          </p>
          {job.apply_by && !job.applied_at && (() => {
            const c = closing(job.apply_by);
            return (
              <p className={`mt-1 text-sm ${c.closed || c.urgent ? "font-medium text-rose-600 dark:text-rose-400" : "text-zinc-600 dark:text-zinc-300"}`}>
                {c.text}
                {c.closed && " (this listing may no longer accept applications)"}
              </p>
            );
          })()}
          <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-sm">
            {job.posting_url && (
              <a className="text-indigo-600 hover:underline dark:text-indigo-400" href={job.posting_url} target="_blank" rel="noopener noreferrer">
                Job posting ↗
              </a>
            )}
            {job.resume_url && (
              <a className="text-indigo-600 hover:underline dark:text-indigo-400" href={job.resume_url} target="_blank" rel="noopener">
                Tailored CV (PDF) ↗
              </a>
            )}
          </div>
        </div>
      </header>

      {/* Not prepared yet: one button scores (if needed) and tailors the CV + email. */}
      {!job.prepared && !isApplied && (
        <Card title={job.stage === "rejected" ? "Below your cut-off, but you can still apply" : "Prepare this application"}>
          <p className="text-sm text-zinc-600 dark:text-zinc-300">
            {job.score === null
              ? "Scores the job against your profile, then writes a tailored CV and an application email."
              : "Writes a tailored CV and an application email from your profile. Nothing is sent."}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" busy={prepare.isPending} onClick={() => prepare.mutate(job.id)}>
              {prepare.isPending ? "Preparing (about 20 seconds)…" : "Prepare application"}
            </Button>
            {job.stage === "rejected" && (
              <Button variant="ghost" busy={restore.isPending} onClick={() => restore.mutate(job.id)}>
                Move to To apply
              </Button>
            )}
          </div>
        </Card>
      )}

      {/* Prepared: the three steps the user does by hand. */}
      {job.prepared && !isApplied && job.email && (
        <>
          <Card step={1} title="Check the tailored CV">
            <p className="text-sm text-zinc-600 dark:text-zinc-300">
              Built only from your profile, reordered and reworded for this job.
            </p>
            {job.resume_url && (
              <LinkButton href={job.resume_url} target="_blank" rel="noopener">
                Open CV (PDF)
              </LinkButton>
            )}
          </Card>

          <Card step={2} title="Check and send the application email">
            <RecipientField
              value={to}
              onChange={setTo}
              hint={job.email.to ? "" : "The posting gives no email: type the HR address, or apply on the job page"}
            />
            {job.email.to && to.trim().toLowerCase() !== job.email.to && (
              <p className="text-xs text-amber-700 dark:text-amber-400">Changed from the posting's address ({job.email.to}).</p>
            )}
            <CopyField label="Subject" text={job.email.subject} />
            <CopyField label="Body" text={job.email.body} multiline />
            <p className="text-xs text-zinc-500 dark:text-zinc-400">Your tailored CV (step 1) is attached as a PDF.</p>
            <div className="flex flex-wrap items-center justify-end gap-2">
              <CopyButton text={`Subject: ${job.email.subject}\n\n${job.email.body}`} label="Copy subject and body" />
              <Button
                variant="primary"
                busy={sendEmail.isPending}
                disabled={!EMAIL.test(to.trim())}
                title={EMAIL.test(to.trim()) ? "Sends from your Gmail and marks this job applied" : "Enter the address to send to"}
                onClick={() => confirmSend(`your application for ${job.role} at ${job.company}, with your CV attached,`, to) &&
                  sendEmail.mutate({ id: job.id, to: to.trim() })}
              >
                Send email
              </Button>
            </div>
          </Card>

          <Card step={3} title="Or apply on the job page, then mark it applied">
            <p className="text-sm text-zinc-600 dark:text-zinc-300">
              Sending the email marks it applied for you. If you apply on the job page instead, mark it here. A follow-up
              is drafted {followupDays} days later.
            </p>
            {job.unresolved_fields.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 text-sm">
                <span className="text-zinc-500">Form fields to fill yourself:</span>
                {job.unresolved_fields.map((f) => (
                  <Chip key={f} tone="warn">
                    {f}
                  </Chip>
                ))}
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              <Button variant="primary" busy={applied.isPending} onClick={() => applied.mutate(job.id)}>
                Mark applied
              </Button>
              {job.ats === "greenhouse" && (
                <Button busy={dryRun.isPending} onClick={() => dryRun.mutate(job.id)} title="Opens a browser and fills the form; never submits">
                  Fill form (dry run)
                </Button>
              )}
              <Button variant="ghost" busy={prepare.isPending} onClick={() => prepare.mutate(job.id)}>
                Redo CV and email
              </Button>
              <Button variant="danger" busy={reject.isPending} onClick={() => reject.mutate(job.id)}>
                Not a fit
              </Button>
            </div>
          </Card>
        </>
      )}

      {/* Applied: follow-up timeline. */}
      {isApplied && fu && (
        <Card
          title={`Applied ${shortDate(job.applied_at)}`}
          aside={
            <Button variant="ghost" className="text-xs" busy={undo.isPending} onClick={() => undo.mutate(job.id)}>
              Undo
            </Button>
          }
        >
          {fu.sent_at ? (
            <p className="text-sm text-zinc-600 dark:text-zinc-300">Follow-up sent {shortDate(fu.sent_at)}.</p>
          ) : fu.body ? (
            <>
              <p className="text-sm text-zinc-600 dark:text-zinc-300">
                Follow-up drafted {shortDate(fu.generated_at)}. Read it, then send it from here, or send it yourself and
                mark it sent.
              </p>
              <RecipientField value={fuTo} onChange={setFuTo} hint="Recruiter or HR address" />
              <CopyField label="Subject" text={fu.subject} />
              <CopyField label="Follow-up" text={fu.body} multiline />
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="primary"
                  busy={sendFollowup.isPending}
                  disabled={!EMAIL.test(fuTo.trim())}
                  title={EMAIL.test(fuTo.trim()) ? "Sends from your Gmail and marks it sent" : "Enter the address to send to"}
                  onClick={() => confirmSend(`this follow-up about ${job.role} at ${job.company}`, fuTo) &&
                    sendFollowup.mutate({ id: job.id, to: fuTo.trim() })}
                >
                  Send follow-up
                </Button>
                <Button busy={followupSent.isPending} onClick={() => followupSent.mutate(job.id)}>
                  Mark sent (sent it myself)
                </Button>
                <Button variant="ghost" busy={draftFollowup.isPending} onClick={() => draftFollowup.mutate(job.id)}>
                  Redraft
                </Button>
              </div>
            </>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm text-zinc-600 dark:text-zinc-300">
                Follow-up will be drafted {relativeDay(fu.due_at)} ({shortDate(fu.due_at)}).
              </p>
              <Button variant="ghost" busy={draftFollowup.isPending} onClick={() => draftFollowup.mutate(job.id)}>
                Draft it now
              </Button>
            </div>
          )}
        </Card>
      )}

      {/* Why this score. */}
      {job.score !== null && (
        <details className="group rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900/60" open={!job.prepared && !isApplied}>
          <summary className="cursor-pointer text-sm font-semibold select-none">Why this score</summary>
          <div className="mt-3 space-y-3 text-sm">
            {job.dealbreakers.length > 0 && (
              <div>
                <div className="mb-1 text-xs font-medium tracking-wide text-rose-600 uppercase dark:text-rose-400">Dealbreakers</div>
                <ul className="list-disc space-y-1 pl-5">
                  {job.dealbreakers.map((d) => (
                    <li key={d}>{d}</li>
                  ))}
                </ul>
              </div>
            )}
            {job.missing_skills.length > 0 && (
              <div>
                <div className="mb-1 text-xs font-medium tracking-wide text-zinc-500 uppercase">Missing skills</div>
                <div className="flex flex-wrap gap-1.5">
                  {job.missing_skills.map((s) => (
                    <Chip key={s}>{s}</Chip>
                  ))}
                </div>
              </div>
            )}
            {job.rationale && <p className="leading-relaxed text-zinc-700 dark:text-zinc-300">{job.rationale}</p>}
          </div>
        </details>
      )}
    </article>
  );
}
