"""Follow-up messages, drafted FOLLOWUP_DAYS after an application is marked applied. Sent only when the
user reads it and presses Send (or copies it, sends it themselves and marks it sent)."""
import json
import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .apply.email_draft import full_name, with_signature
from .config import settings
from .db import SessionLocal
from .llm import ask
from .models import Application, Job
from .profile import for_prompt, load_profile, profile_for_jd

log = logging.getLogger(__name__)

SYSTEM = """Write the body of a short, polite follow-up email (60 to 90 words) about a job application.
Mention the role and company, restate interest with one specific point taken ONLY from the candidate
profile, and ask about next steps. Start with a greeting line such as 'Dear Hiring Team,'. No subject,
no sign-off, name or contact details: they are added separately. No claims beyond the profile. No clichés."""


def subject(profile: dict, role_title: str) -> str:
    return f"Following up: {role_title.strip()} application - {full_name(profile)}"


def draft_followup(profile: dict, job: Job, applied_at: datetime) -> str:
    """Follow-up email body including the signature."""
    p = profile_for_jd(profile, job.jd_raw, job.location or "")
    user = (f"PROFILE:\n{json.dumps(for_prompt(p), indent=1)}\n\nJOB: {job.role_title.strip()} at {job.company}\n"
            f"APPLIED ON: {applied_at:%d %B %Y}\n\nJD:\n{job.jd_raw[:4000]}")
    text = ask(SYSTEM, user, max_tokens=400).strip()
    if not text:
        raise ValueError("model returned an empty follow-up")
    return with_signature(profile, text)


def due(app: Application, now: datetime | None = None) -> bool:
    now = now or datetime.utcnow()
    return bool(app.submitted_at) and app.submitted_at + timedelta(days=settings.followup_days) <= now


def generate_followup(db: Session, app: Application) -> Application:
    job = db.get(Job, app.job_id)
    app.followup_text = draft_followup(load_profile(), job, app.submitted_at)
    app.followup_generated_at = datetime.utcnow()
    db.commit()
    return app


def generate_due_followups(db: Session, now: datetime | None = None, limit: int = 5) -> int:
    """Draft follow-ups for applications that are due and don't have one yet. Each is committed on its
    own, so one failure (rate limit, bad response) doesn't lose the others; failures retry next round."""
    now = now or datetime.utcnow()
    cutoff = now - timedelta(days=settings.followup_days)
    pending = db.scalars(
        select(Application).where(Application.submitted_at <= cutoff, Application.followup_text.is_(None))
        .order_by(Application.submitted_at).limit(limit)
    ).all()
    made = 0
    for app in pending:
        try:
            generate_followup(db, app)
            made += 1
        except Exception:
            db.rollback()
            log.exception("follow-up for job %s failed; will retry", app.job_id)
    return made


def run_due_followups() -> int:
    with SessionLocal() as db:
        return generate_due_followups(db)
