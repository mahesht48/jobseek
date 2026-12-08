from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("source", "external_job_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    external_job_id: Mapped[str] = mapped_column(String(128))
    company: Mapped[str] = mapped_column(String(128))
    role_title: Mapped[str] = mapped_column(String(256))
    location: Mapped[str] = mapped_column(String(256), default="")
    jd_raw: Mapped[str] = mapped_column(Text, default="")
    apply_url: Mapped[str] = mapped_column(String(1024))
    ats_platform: Mapped[str] = mapped_column(String(32))
    discovered_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    apply_by: Mapped[date | None] = mapped_column(Date, nullable=True)  # closing date, when the listing gives one


class Evaluation(Base):
    __tablename__ = "evaluations"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), unique=True)
    match_score: Mapped[int] = mapped_column(Integer)
    missing_skills: Mapped[list] = mapped_column(JSON, default=list)
    dealbreakers: Mapped[list] = mapped_column(JSON, default=list)
    unresolved_fields: Mapped[list] = mapped_column(JSON, default=list)  # filler couldn't fill these
    email_drafted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # Gmail draft saved
    email_to: Mapped[str | None] = mapped_column(String(320), nullable=True)
    rationale: Mapped[str] = mapped_column(Text, default="")
    tailored_resume_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    cover_letter_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # PENDING_REVIEW | APPROVED | REJECTED | NEEDS_MANUAL | SUBMITTED
    status: Mapped[str] = mapped_column(String(24), default="PENDING_REVIEW")


class Application(Base):
    __tablename__ = "applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), unique=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    screenshot_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    current_stage: Mapped[str] = mapped_column(String(24), default="APPLIED")
    # Follow-up drafted FOLLOWUP_DAYS after submitted_at; the user sends it and marks it sent.
    followup_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    followup_generated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    followup_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
