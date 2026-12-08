import asyncio
import csv
import io
import json
import logging
import subprocess
import sys
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import api, followup
from .apply import email_draft, greenhouse
from .apply.run import REVIEWABLE, NotFillable, load_fillable, mark_submitted, record_result
from .config import settings
from .db import Base, engine, get_db
from .ingest import parks, scan
from .ingest.boards import (fetch_ashby, fetch_greenhouse, fetch_lever, fetch_smartrecruiters, fetch_workable,
                             fetch_zohorecruit, passes_filter)
from .models import Application, Evaluation, Job
from .profile import load_profile
from .scoring.scorer import score_job
from .tailor.tailor import tailor

log = logging.getLogger(__name__)


async def _followup_loop() -> None:
    """Every FOLLOWUP_CHECK_SECONDS, draft follow-ups that have become due (runs only while the server runs;
    anything missed is picked up on the next check after a restart)."""
    while True:
        try:
            n = await asyncio.to_thread(followup.run_due_followups)
            if n:
                log.info("drafted %d follow-up(s)", n)
        except Exception:
            log.exception("follow-up check failed")
        await asyncio.sleep(settings.followup_check_seconds)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_followup_loop()) if settings.followup_check_seconds > 0 else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="Job Agent", lifespan=lifespan)
Base.metadata.create_all(engine)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
app.include_router(api.router)


@app.post("/ingest")
def ingest(db: Session = Depends(get_db)):
    prefs = load_profile()["preferences"]
    cfg = json.load(open(settings.companies_path))
    found = [j for t in cfg.get("greenhouse", []) for j in fetch_greenhouse(t)]
    found += [j for s in cfg.get("lever", []) for j in fetch_lever(s)]
    found += [j for b in cfg.get("ashby", []) for j in fetch_ashby(b)]
    for a in cfg.get("workable", []):
        try:
            found += fetch_workable(a)
        except Exception as e:  # throttled (429) or account gone: skip it this time, keep the rest
            log.warning("Workable %s skipped: %s", a, e)
    fetched = len(found)

    def known(source: str, ext_id: str) -> bool:
        return db.scalar(select(Job.id).where(Job.source == source, Job.external_job_id == ext_id)) is not None

    def keep(title: str, loc: str) -> bool:
        return passes_filter({"role_title": title, "location": loc}, prefs)

    # Large boards and public job pages (IT parks): filtered and de-duplicated before any detail page is opened.
    for company in cfg.get("smartrecruiters", []):
        listed, jobs = fetch_smartrecruiters(company, seen=lambda ext_id: known("smartrecruiters", ext_id), keep=keep)
        fetched += listed
        found += jobs
    for name in cfg.get("pages", []):
        listed, jobs = parks.FETCHERS[name](seen=lambda ext_id, n=name: known(n, ext_id), keep=keep)
        fetched += listed
        found += jobs
    for site in cfg.get("zohorecruit", []):
        try:
            listed, jobs = fetch_zohorecruit(site, seen=lambda ext_id: known("zohorecruit", ext_id), keep=keep)
        except Exception as e:  # site moved or down: skip it this time, keep the rest
            log.warning("Zoho Recruit %s skipped: %s", site, e)
            continue
        fetched += listed
        found += jobs
    # Watched company careers pages (read like "Check a careers page"); one bad page doesn't stop the rest.
    for entry in cfg.get("careers", []):
        try:
            listed, jobs = scan.fetch_careers(entry, seen=lambda ext_id: known("careers", ext_id))
        except Exception as e:
            log.warning("Careers page %s skipped: %s", entry, e)
            continue
        fetched += listed
        found += jobs

    new = 0
    for j in filter(lambda x: passes_filter(x, prefs), found):
        if not known(j["source"], j["external_job_id"]):
            db.add(Job(**j))
            new += 1
    db.commit()
    return {"fetched": fetched, "new_after_filter": new}


@app.post("/evaluate")
def evaluate(limit: int = 10, db: Session = Depends(get_db)):
    profile = load_profile()
    jobs = db.scalars(
        select(Job).outerjoin(Evaluation).where(Evaluation.id.is_(None)).limit(limit)
    ).all()
    results = []
    for job in jobs:
        s = score_job(profile, job.role_title, job.jd_raw, location=job.location or "")
        ev = Evaluation(
            job_id=job.id, match_score=s["score"], missing_skills=s.get("missing_skills", []),
            dealbreakers=s.get("dealbreakers", []), rationale=s.get("rationale", ""),
            status="PENDING_REVIEW" if s["score"] >= settings.min_score else "REJECTED",
        )
        if s["score"] >= settings.auto_prepare_score:  # only spend tailoring tokens on strong matches;
            # MIN_SCORE..AUTO_PREPARE_SCORE-1 land in "To apply" with a Prepare button instead
            try:
                t = tailor(profile, job.role_title, job.company, job.jd_raw, job.id, location=job.location or "")
                ev.tailored_resume_path, ev.cover_letter_text = t["resume_path"], t["cover_letter"]
            except Exception:  # keep the score; the Prepare button can retry
                log.exception("Auto-prepare failed for job %s", job.id)
        db.add(ev)
        db.commit()  # one job at a time, so a later provider error doesn't lose earlier scores
        results.append({"job": f"{job.company}: {job.role_title}", "score": s["score"]})
    return results


@app.get("/review", response_class=HTMLResponse)
def review(request: Request, msg: str = "", db: Session = Depends(get_db)):
    def rows(status: str):
        return db.execute(
            select(Evaluation, Job).join(Job).where(Evaluation.status == status)
            .order_by(Evaluation.match_score.desc())
        ).all()

    return templates.TemplateResponse(request, "review.html", {
        "pending": rows("PENDING_REVIEW"), "manual": rows("NEEDS_MANUAL"), "msg": msg, "active": "review"})


STATUS_LABELS = {"NEW": "Not scored yet", "PENDING_REVIEW": "Pending review", "NEEDS_MANUAL": "Needs manual",
                 "SUBMITTED": "Submitted", "REJECTED": "Rejected", "APPROVED": "Approved"}


def _all_applications(db: Session) -> list[dict]:
    """Every job found, with its evaluation and application if any; best score first."""
    rows = db.execute(
        select(Job, Evaluation, Application)
        .outerjoin(Evaluation, Evaluation.job_id == Job.id)
        .outerjoin(Application, Application.job_id == Job.id)
        .order_by(Evaluation.match_score.desc().nulls_last(), Job.discovered_at.desc())
    ).all()
    return [{
        "job": j, "ev": e, "app": a,
        "status": e.status if e else "NEW",
        "label": STATUS_LABELS.get(e.status if e else "NEW", e.status if e else "NEW"),
        "score": e.match_score if e else None,
    } for j, e, a in rows]


@app.get("/applications", response_class=HTMLResponse)
def applications(request: Request, status: str = "", db: Session = Depends(get_db)):
    rows = _all_applications(db)
    counts = Counter(r["status"] for r in rows)
    shown = [r for r in rows if not status or r["status"] == status]
    return templates.TemplateResponse(request, "applications.html", {
        "rows": shown, "total": len(rows), "counts": counts, "labels": STATUS_LABELS,
        "status": status, "active": "applications", "msg": "", "min_score": settings.min_score})


@app.get("/applications.csv")
def applications_csv(db: Session = Depends(get_db)):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["company", "role", "location", "score", "status", "applied_at", "email_drafted_at", "email_to",
                "missing_skills", "dealbreakers", "rationale", "posting_url", "discovered_at"])
    for r in _all_applications(db):
        j, e, a = r["job"], r["ev"], r["app"]
        w.writerow([j.company, j.role_title.strip(), j.location, r["score"] if r["score"] is not None else "",
                    r["label"], a.submitted_at.isoformat(" ", "minutes") if a and a.submitted_at else "",
                    e.email_drafted_at.isoformat(" ", "minutes") if e and e.email_drafted_at else "",
                    (e.email_to or "") if e else "",
                    "; ".join(e.missing_skills) if e else "", "; ".join(e.dealbreakers) if e else "",
                    e.rationale if e else "", j.apply_url, j.discovered_at.isoformat(" ", "minutes")])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="applications.csv"'})


@app.get("/evaluations/{eid}/resume")
def resume_pdf(eid: int, db: Session = Depends(get_db)):
    ev = db.get(Evaluation, eid)
    if not ev or not ev.tailored_resume_path or not Path(ev.tailored_resume_path).is_file():
        raise HTTPException(404, "No resume PDF for this evaluation")
    return FileResponse(ev.tailored_resume_path, media_type="application/pdf")


def _back(msg: str) -> RedirectResponse:
    return RedirectResponse(f"/review?msg={quote(msg)}", status_code=303)


@app.post("/review/{eid}/approve")
def review_approve(eid: int, db: Session = Depends(get_db)):
    """Page button: launches the dry-run CLI, which never submits, and returns immediately."""
    try:
        load_fillable(db, eid)
    except NotFillable as e:
        return _back(f"#{eid}: {e.detail}")
    subprocess.Popen([sys.executable, "-m", "app.apply.run", str(eid)])
    return _back(f"#{eid}: browser opened for a dry run. Close the tab when done, then refresh.")


@app.post("/review/{eid}/draft-email")
def review_draft_email(eid: int, db: Session = Depends(get_db)):
    """Save an application email with the tailored resume to Gmail Drafts. Never sends."""
    ev = db.get(Evaluation, eid)
    if not ev or ev.status not in REVIEWABLE:
        return _back(f"#{eid}: not in a reviewable state")
    if ev.email_drafted_at:
        return _back(f"#{eid}: a Gmail draft was already saved on {ev.email_drafted_at:%d %b %H:%M}")
    if not (ev.cover_letter_text and ev.tailored_resume_path and Path(ev.tailored_resume_path).is_file()):
        return _back(f"#{eid}: needs a tailored resume and cover note first")
    job = db.get(Job, ev.job_id)
    to = email_draft.application_address(job.jd_raw)
    try:
        msg = email_draft.build_message(load_profile(), job.role_title, job.company, ev.cover_letter_text,
                                        ev.tailored_resume_path, to)
        email_draft.save_draft(msg)
    except Exception as e:  # show login/config problems on the page instead of a 500
        return _back(f"#{eid}: Gmail draft not saved: {e}")
    ev.email_drafted_at, ev.email_to = datetime.utcnow(), to
    db.commit()
    where = f"to {to}" if to else "with no recipient: the posting lists no application email, add one in Gmail"
    return _back(f"#{eid}: draft saved in Gmail Drafts {where}. Review it there and press Send yourself.")


@app.post("/review/{eid}/submitted")
def review_mark_submitted(eid: int, db: Session = Depends(get_db)):
    """For applications submitted by hand after a dry run."""
    ev = db.get(Evaluation, eid)
    if not ev or ev.status not in REVIEWABLE:
        return _back(f"#{eid}: not in a reviewable state")
    mark_submitted(db, ev)
    db.commit()
    return _back(f"#{eid} marked submitted")


@app.post("/review/{eid}/reject")
def review_reject(eid: int, db: Session = Depends(get_db)):
    if not db.get(Evaluation, eid):
        return _back(f"#{eid}: not found")
    reject(eid, db=db)
    return _back(f"#{eid} rejected")


@app.post("/evaluations/{eid}/reject")
def reject(eid: int, db: Session = Depends(get_db)):
    ev = db.get(Evaluation, eid)
    ev.status = "REJECTED"
    db.commit()
    return {"ok": True}


@app.post("/evaluations/{eid}/apply")
def apply_now(eid: int, submit: bool = False, db: Session = Depends(get_db)):
    """submit=false (default) fills the form and stops. submit=true clicks Submit."""
    try:
        ev, job = load_fillable(db, eid)
    except NotFillable as e:
        raise HTTPException(e.code, e.detail)
    if submit:
        today = datetime.utcnow() - timedelta(days=1)
        n = db.query(Application).filter(Application.submitted_at > today).count()
        if n >= settings.daily_apply_cap:
            raise HTTPException(429, "Daily cap reached")
    res = greenhouse.apply(job.apply_url, load_profile(), ev.tailored_resume_path, job.id, submit=submit)
    record_result(db, ev, res)
    return res


# The built React frontend (frontend/dist, from `npm run build`) is served at /. Mounted last so every
# API and page route above wins. In development, use the Vite dev server instead (see README).
_dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if _dist.is_dir():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
