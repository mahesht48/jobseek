"""Dry-run the form filler for one evaluation and leave the browser open for the user.

    python -m app.apply.run <evaluation_id>

Never submits. The result (NEEDS_MANUAL + unresolved fields, or DRY_RUN) is saved as soon as the
form is filled, so /review shows it on refresh while the window is still open.
"""
import sys
from datetime import datetime

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Application, Evaluation, Job
from ..profile import load_profile
from . import greenhouse

REVIEWABLE = ("PENDING_REVIEW", "NEEDS_MANUAL")


class NotFillable(Exception):
    def __init__(self, code: int, detail: str):
        super().__init__(detail)
        self.code, self.detail = code, detail


def load_fillable(db: Session, eid: int) -> tuple[Evaluation, Job]:
    ev = db.get(Evaluation, eid)
    if not ev or ev.status not in REVIEWABLE:
        raise NotFillable(400, "Not in a reviewable state")
    job = db.get(Job, ev.job_id)
    if job.ats_platform != "greenhouse":
        raise NotFillable(501, f"{job.ats_platform} filler not built yet; apply manually at {job.apply_url}")
    return ev, job


def mark_submitted(db: Session, ev: Evaluation, screenshot: str | None = None) -> None:
    ev.status = "SUBMITTED"
    ev.unresolved_fields = []
    db.add(Application(job_id=ev.job_id, submitted_at=datetime.utcnow(), screenshot_path=screenshot))


def record_result(db: Session, ev: Evaluation, res: dict) -> None:
    if res["status"] == "SUBMITTED":
        mark_submitted(db, ev, res["screenshot"])
    elif res["status"] == "NEEDS_MANUAL":
        ev.status, ev.unresolved_fields = "NEEDS_MANUAL", res["unresolved"]
    else:  # clean DRY_RUN: everything filled, back in the normal queue
        ev.status, ev.unresolved_fields = "PENDING_REVIEW", []
    db.commit()


def main(argv: list[str]) -> int:
    if len(argv) != 1 or not argv[0].isdigit():
        print("usage: python -m app.apply.run <evaluation_id>", file=sys.stderr)
        return 2
    eid = int(argv[0])
    with SessionLocal() as db:
        try:
            ev, job = load_fillable(db, eid)
        except NotFillable as e:
            print(f"#{eid}: {e.detail}", file=sys.stderr)
            return 1

        def on_filled(res: dict) -> None:
            record_result(db, ev, res)
            left = ", ".join(res["unresolved"]) or "none"
            print(f"#{eid} {res['status']}; unresolved: {left}. Close the browser tab when done.")

        greenhouse.apply(job.apply_url, load_profile(), ev.tailored_resume_path, job.id,
                         submit=False, wait_for_close=True, on_filled=on_filled)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
