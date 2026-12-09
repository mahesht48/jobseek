"""JSON API for the React frontend. Keyed by job id, so jobs that were never scored work too.

Nothing here submits an application on its own. Emails are sent only from the Send buttons, after the
user has read the recipient, the email and the CV; everything else is drafted for the user to copy.
"""
import logging
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import followup
from .apply import email_draft
from .apply.run import NotFillable, load_fillable
from .config import settings
from .db import get_db
from .ingest import boards, manual, scan
from .models import Application, Evaluation, Job
from .profile import load_profile, profile_for_jd
from .scoring.scorer import score_job
from .tailor.tailor import cover_problems, tailor

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)


def _describe(err: Exception) -> str:
    """Error text for the UI; some exceptions (e.g. NotImplementedError) have an empty message."""
    text = str(err).strip()
    return (f"{type(err).__name__}: {text}" if text else f"{type(err).__name__} (see the server terminal)")[:400]


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def _stage(e: Evaluation | None, a: Application | None) -> str:
    if a:
        return "followup" if a.followup_text and not a.followup_sent_at else "applied"
    if not e:
        return "new"
    return "rejected" if e.status == "REJECTED" else "ready"


def _item(profile: dict, j: Job, e: Evaluation | None, a: Application | None) -> dict:
    prepared = bool(e and e.cover_letter_text and e.tailored_resume_path and Path(e.tailored_resume_path).is_file())
    email = None
    if prepared:
        subj, body = email_draft.compose(profile, j.role_title, e.cover_letter_text)
        email = {"to": email_draft.application_address(j.jd_raw), "subject": subj, "body": body}
    fu = None
    if a and a.submitted_at:
        fu = {"due_at": _iso(a.submitted_at + timedelta(days=settings.followup_days)),
              "subject": followup.subject(profile, j.role_title),
              "body": email_draft.resign(profile, a.followup_text) if a.followup_text else None,
              # where the application was emailed, else the posting's address: prefilled for Send, never assumed
              "to": (e.email_to if e and e.email_to else None) or email_draft.application_address(j.jd_raw),
              "generated_at": _iso(a.followup_generated_at), "sent_at": _iso(a.followup_sent_at)}
    return {
        "id": j.id, "evaluation_id": e.id if e else None,
        "company": j.company, "role": j.role_title.strip(), "location": j.location.strip(),
        "posting_url": j.apply_url if j.apply_url.startswith(("https://", "http://")) else None,
        "ats": j.ats_platform, "source": j.source, "discovered_at": _iso(j.discovered_at),
        "apply_by": j.apply_by.isoformat() if j.apply_by else None,
        "stage": _stage(e, a), "status": e.status if e else "NEW",
        "score": e.match_score if e else None,
        "missing_skills": e.missing_skills if e else [], "dealbreakers": e.dealbreakers if e else [],
        "rationale": e.rationale if e else "", "unresolved_fields": (e.unresolved_fields or []) if e else [],
        "prepared": prepared,  # ?v= changes on every redo, so the browser never shows an older copy of the CV
        "resume_url": f"/api/jobs/{j.id}/resume?v={Path(e.tailored_resume_path).stat().st_mtime_ns}"
        if prepared else None,
        "email": email, "applied_at": _iso(a.submitted_at) if a else None, "followup": fu,
    }


def _load(db: Session, job_id: int) -> tuple[Job, Evaluation | None, Application | None]:
    j = db.get(Job, job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    e = db.scalar(select(Evaluation).where(Evaluation.job_id == job_id))
    a = db.scalar(select(Application).where(Application.job_id == job_id))
    return j, e, a


def _one(db: Session, job_id: int) -> dict:
    return _item(load_profile(), *_load(db, job_id))


@router.get("/settings")
def get_settings():
    return {"min_score": settings.min_score, "auto_prepare_score": settings.auto_prepare_score,
            "followup_days": settings.followup_days,
            "model": settings.model, "scoring_model": settings.scoring_model or settings.model,
            "provider": settings.llm_provider}


@router.get("/jobs")
def list_jobs(db: Session = Depends(get_db)):
    profile = load_profile()
    rows = db.execute(
        select(Job, Evaluation, Application)
        .outerjoin(Evaluation, Evaluation.job_id == Job.id)
        .outerjoin(Application, Application.job_id == Job.id)
        .order_by(Evaluation.match_score.desc().nulls_last(), Job.discovered_at.desc())
    ).all()
    return [_item(profile, j, e, a) for j, e, a in rows]


class NewJob(BaseModel):
    url: str = ""
    description: str = ""
    title: str = ""
    company: str = ""
    location: str = ""


@router.post("/jobs")
def add_job(body: NewJob, db: Session = Depends(get_db)):
    """Add a job by hand: a pasted description and/or a link (see app/ingest/manual.py).
    Skips the title/location filters, since the user chose this job."""
    # The same job pasted again (same text, or same non-ATS link): open it, before any parsing or AI call.
    text, url = manual.normalize(body.description), body.url.strip().rstrip("/")
    existing = None
    if (text or url) and not boards.parse_ats_url(body.url):
        existing = next((m for m in db.scalars(select(Job).where(Job.source == "manual"))
                         if (text and manual.normalize(m.jd_raw) == text)
                         or (url and m.apply_url.rstrip("/") == url)), None)
    if not existing:
        try:
            fields = manual.build_job(body.url, body.description, body.title, body.company, body.location)
        except manual.AddJobError as e:
            raise HTTPException(422, str(e))
        except Exception as e:  # title/company extraction hit a provider error
            raise HTTPException(502, f"AI provider error, fill in the title and company or try again: {str(e)[:300]}")
        existing = db.scalar(select(Job).where(Job.source == fields["source"],
                                               Job.external_job_id == fields["external_job_id"]))
    if existing:
        return {"job": _one(db, existing.id), "existing": True}
    j = Job(**fields)
    db.add(j)
    db.commit()
    return {"job": _one(db, j.id), "existing": False}


class ScanRequest(BaseModel):
    url: str


@router.post("/scan")
def scan_page(body: ScanRequest):
    """List the openings on a careers page the user pasted (see app/ingest/scan.py)."""
    try:
        return scan.scan(body.url)
    except scan.ScanError as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # provider error in the AI fallback, or an unexpected page
        log.exception("Scanning %s failed", body.url)
        raise HTTPException(502, f"Couldn't check that page: {_describe(e)}")


@router.post("/scan/add")
def scan_add(body: NewJob, db: Session = Depends(get_db)):
    """Add one job from a scanned page. Its description is read from the job's own page when the scan
    didn't already have it (ATS links are read through their APIs by add_job)."""
    if not body.description.strip() and not boards.parse_ats_url(body.url):
        try:
            body.description = scan.job_text(body.url)
        except scan.ScanError as e:
            raise HTTPException(422, str(e))
    return add_job(body, db)


@router.get("/jobs/{job_id}/resume")
def job_resume(job_id: int, db: Session = Depends(get_db)):
    j, e, _ = _load(db, job_id)
    if not e or not e.tailored_resume_path or not Path(e.tailored_resume_path).is_file():
        raise HTTPException(404, "No tailored resume for this job yet")
    name = email_draft.full_name(load_profile()).replace(" ", "_")
    return FileResponse(e.tailored_resume_path, media_type="application/pdf",
                        filename=f"{name}_Resume_{j.company}.pdf", content_disposition_type="inline",
                        headers={"Cache-Control": "no-store"})


@router.post("/jobs/{job_id}/prepare")
def prepare(job_id: int, db: Session = Depends(get_db)):
    """Score (if needed) and tailor a CV + application email for this job, whatever its score."""
    j, e, a = _load(db, job_id)
    profile = load_profile()
    try:
        if not e:
            s = score_job(profile, j.role_title, j.jd_raw, location=j.location or "")
            e = Evaluation(job_id=j.id, match_score=s["score"], missing_skills=s.get("missing_skills", []),
                           dealbreakers=s.get("dealbreakers", []), rationale=s.get("rationale", ""),
                           status="PENDING_REVIEW" if s["score"] >= settings.min_score else "REJECTED")
            db.add(e)
        t = tailor(profile, j.role_title, j.company, j.jd_raw, j.id, location=j.location or "")
    except ValueError as err:  # the fabrication guard refused every attempt, or unparseable model output
        db.commit()  # keep the score even if tailoring failed
        raise HTTPException(422, f"Couldn't tailor this one: {err}")
    except Exception as err:  # provider down, quota, network, PDF step: say what failed instead of a bare 500
        log.exception("prepare failed for job %s", job_id)  # full traceback in the server terminal
        db.commit()
        raise HTTPException(502, f"Preparing failed: {_describe(err)}")
    e.tailored_resume_path, e.cover_letter_text = t["resume_path"], t["cover_letter"]
    if not a:
        e.status = "PENDING_REVIEW"
    db.commit()
    return _one(db, job_id)


@router.post("/jobs/{job_id}/applied")
def mark_applied(job_id: int, db: Session = Depends(get_db)):
    j, e, a = _load(db, job_id)
    if a:
        raise HTTPException(409, "Already marked applied")
    db.add(Application(job_id=j.id, submitted_at=datetime.utcnow()))
    if e:
        e.status, e.unresolved_fields = "SUBMITTED", []
    db.commit()
    return _one(db, job_id)


@router.delete("/jobs/{job_id}/applied")
def unmark_applied(job_id: int, db: Session = Depends(get_db)):
    """Undo a mis-click on Mark applied."""
    j, e, a = _load(db, job_id)
    if not a:
        raise HTTPException(404, "Not marked applied")
    db.delete(a)
    if e:
        e.status = "PENDING_REVIEW"
    db.commit()
    return _one(db, job_id)


@router.post("/jobs/{job_id}/reject")
def reject_job(job_id: int, db: Session = Depends(get_db)):
    j, e, a = _load(db, job_id)
    if not e:
        raise HTTPException(400, "Score this job before rejecting it")
    if a:
        raise HTTPException(409, "Already applied")
    e.status = "REJECTED"
    db.commit()
    return _one(db, job_id)


@router.post("/jobs/{job_id}/restore")
def restore_job(job_id: int, db: Session = Depends(get_db)):
    """Move a rejected job back to the to-apply list (prepare it to get a CV and email)."""
    j, e, a = _load(db, job_id)
    if not e or e.status != "REJECTED":
        raise HTTPException(400, "Only rejected jobs can be restored")
    e.status = "PENDING_REVIEW"
    db.commit()
    return _one(db, job_id)


@router.post("/jobs/{job_id}/followup")
def make_followup(job_id: int, db: Session = Depends(get_db)):
    """Draft (or redraft) the follow-up now, without waiting for it to become due."""
    j, e, a = _load(db, job_id)
    if not a:
        raise HTTPException(400, "Mark the application as applied first")
    if a.followup_sent_at:
        raise HTTPException(409, "Follow-up already sent")
    try:
        followup.generate_followup(db, a)
    except Exception as err:
        log.exception("follow-up failed for job %s", job_id)
        db.rollback()
        raise HTTPException(502, f"Could not draft the follow-up: {_describe(err)}")
    return _one(db, job_id)


@router.post("/jobs/{job_id}/followup-sent")
def followup_sent(job_id: int, db: Session = Depends(get_db)):
    j, e, a = _load(db, job_id)
    if not a or not a.followup_text:
        raise HTTPException(400, "No follow-up drafted yet")
    a.followup_sent_at = datetime.utcnow()
    db.commit()
    return _one(db, job_id)


class SendRequest(BaseModel):
    to: str


_send_lock = threading.Lock()  # one send at a time, so a double click can't pass the "already sent" check twice


def _recipient(to: str) -> str:
    if problem := email_draft.recipient_problem(to):
        raise HTTPException(400, problem)
    return to.strip().lower()


def _send(msg) -> None:
    try:
        email_draft.send_message(msg)
    except Exception as err:  # login, network, refused recipient: nothing is recorded as sent
        log.exception("sending to %s failed", msg["To"])
        raise HTTPException(502, f"Not sent: {_describe(err)}")


@router.post("/jobs/{job_id}/send-email")
def send_email(job_id: int, body: SendRequest, db: Session = Depends(get_db)):
    """The Send button: the user has checked the CV, the email and the recipient. Sends the application
    email with the CV attached from their Gmail and marks the job applied. Never sends twice for a job,
    and stops at DAILY_APPLY_CAP applications a day."""
    to = _recipient(body.to)
    with _send_lock:
        j, e, a = _load(db, job_id)
        if a:
            raise HTTPException(409, "Already applied to this job: not sent again")
        if not (e and e.cover_letter_text and e.tailored_resume_path and Path(e.tailored_resume_path).is_file()):
            raise HTTPException(400, "Prepare the CV and email first")
        since = datetime.utcnow() - timedelta(days=1)
        sent_today = db.scalar(select(func.count(Application.id)).where(Application.submitted_at > since))
        if sent_today >= settings.daily_apply_cap:
            raise HTTPException(429, f"Daily limit reached ({settings.daily_apply_cap} applications in 24 hours)")
        profile = load_profile()
        if problems := cover_problems(profile_for_jd(profile, j.jd_raw, j.location or ""), e.cover_letter_text,
                                      j.role_title, j.company):
            raise HTTPException(422, f"Not sent: the email states things your profile doesn't ({'; '.join(problems)}). "
                                     "Press Redo CV and email, then check it again.")
        _send(email_draft.build_message(profile, j.role_title, j.company, e.cover_letter_text,
                                        e.tailored_resume_path, to))
        db.add(Application(job_id=j.id, submitted_at=datetime.utcnow(), notes=f"Emailed to {to}"))
        e.status, e.unresolved_fields, e.email_to = "SUBMITTED", [], to
        db.commit()
    return _one(db, job_id)


@router.post("/jobs/{job_id}/followup/send")
def send_followup(job_id: int, body: SendRequest, db: Session = Depends(get_db)):
    """The Send button on a drafted follow-up the user has read. Sends it once and marks it sent."""
    to = _recipient(body.to)
    with _send_lock:
        j, e, a = _load(db, job_id)
        if not a or not a.followup_text:
            raise HTTPException(400, "No follow-up drafted yet")
        if a.followup_sent_at:
            raise HTTPException(409, "Follow-up already sent")
        profile = load_profile()
        _send(email_draft.text_message(profile, followup.subject(profile, j.role_title),
                                       email_draft.resign(profile, a.followup_text), to))
        a.followup_sent_at = datetime.utcnow()
        a.notes = "; ".join(x for x in (a.notes, f"Follow-up emailed to {to}") if x)
        db.commit()
    return _one(db, job_id)


@router.post("/followups/run")
def run_followups(db: Session = Depends(get_db)):
    return {"drafted": followup.generate_due_followups(db)}


@router.post("/jobs/{job_id}/dry-run")
def dry_run(job_id: int, db: Session = Depends(get_db)):
    """Open the form filler in a browser (dry run, never submits) for Greenhouse jobs."""
    j, e, a = _load(db, job_id)
    if not e:
        raise HTTPException(400, "Prepare this job first")
    try:
        load_fillable(db, e.id)
    except NotFillable as err:
        raise HTTPException(err.code, err.detail)
    subprocess.Popen([sys.executable, "-m", "app.apply.run", str(e.id)])
    return {"ok": True}
