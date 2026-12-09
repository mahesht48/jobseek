"""Send buttons: the application email and the follow-up go out only on an explicit request, once,
to a checked address, within the daily cap. Gmail is faked: nothing leaves the machine."""
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.api as api
import app.followup as followup
import app.main as main
from app.apply import email_draft
from app.config import settings
from app.db import SessionLocal
from app.models import Application, Job


class FakeSMTP:
    sent, logins, fail = [], [], None

    def __init__(self, host, port, context=None, timeout=None):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, password):
        FakeSMTP.logins.append((self.host, self.port, user, password))

    def send_message(self, msg):
        if FakeSMTP.fail:
            raise FakeSMTP.fail
        FakeSMTP.sent.append(msg)
        return {}


@pytest.fixture
def client(monkeypatch):
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.fail = [], [], None
    monkeypatch.setattr(email_draft.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(settings, "gmail_address", "me@gmail.com")
    monkeypatch.setattr(settings, "gmail_app_password", "abcd efgh ijkl mnop")
    monkeypatch.setattr(settings, "daily_apply_cap", 15)

    def fake_tailor(profile, title, company, jd, job_id, **k):
        pdf = Path(settings.output_dir) / "resumes" / f"job_{job_id}.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF-1.4 tailored")
        return {"resume_path": str(pdf), "cover_letter": "Dear Hiring Team,\n\nI'd like to apply."}

    monkeypatch.setattr(api, "score_job", lambda *a, **k: {"score": 88, "missing_skills": [], "dealbreakers": [],
                                                          "rationale": "Good."})
    monkeypatch.setattr(api, "tailor", fake_tailor)
    monkeypatch.setattr(followup, "ask", lambda *a, **k: "Dear Hiring Team,\n\nChecking in.")
    return TestClient(main.app)


def _prepared(c, key, jd="Send your CV to jobs@acme.io"):
    with SessionLocal() as db:
        j = Job(source="infopark", external_job_id=key, company="Acme", role_title="AI Engineer", location="Kochi",
                jd_raw=jd, apply_url="https://example.com/job", ats_platform="infopark")
        db.add(j)
        db.commit()
        jid = j.id
    assert c.post(f"/api/jobs/{jid}/prepare").status_code == 200
    return jid


def test_send_application_email_attaches_cv_and_marks_applied(client):
    jid = _prepared(client, "send-1")
    item = client.post(f"/api/jobs/{jid}/send-email", json={"to": " Jobs@Acme.io "}).json()
    assert item["stage"] == "applied" and item["applied_at"]
    assert FakeSMTP.logins == [("smtp.gmail.com", 465, "me@gmail.com", "abcdefghijklmnop")]
    msg = FakeSMTP.sent[0]
    assert msg["To"] == "jobs@acme.io" and msg["Subject"] == "Application for AI Engineer - Your Name"
    assert "I'd like to apply." in msg.get_body(("plain",)).get_content()
    assert next(msg.iter_attachments()).get_content() == b"%PDF-1.4 tailored"
    with SessionLocal() as db:
        a = db.query(Application).filter_by(job_id=jid).one()
        assert a.notes == "Emailed to jobs@acme.io"
    # A second click never sends again.
    r = client.post(f"/api/jobs/{jid}/send-email", json={"to": "jobs@acme.io"})
    assert r.status_code == 409 and len(FakeSMTP.sent) == 1


@pytest.mark.parametrize("to, why", [
    ("", "valid email"), ("not an email", "valid email"), ("a@b.io, c@d.io", "valid email"),
    ("privacy@acme.io", "doesn't look like an address for applications"),
    ("noreply@acme.io", "doesn't look like an address for applications"),
])
def test_bad_recipients_are_refused_before_anything_is_sent(client, to, why):
    jid = _prepared(client, f"bad-{to}")
    r = client.post(f"/api/jobs/{jid}/send-email", json={"to": to})
    assert r.status_code == 400 and why in r.json()["detail"] and FakeSMTP.sent == []


def test_unprepared_jobs_and_daily_cap_are_refused(client, monkeypatch):
    with SessionLocal() as db:
        j = Job(source="infopark", external_job_id="raw", company="Acme", role_title="AI Engineer", jd_raw="x",
                apply_url="https://example.com/raw", ats_platform="infopark")
        db.add(j)
        db.commit()
        raw = j.id
    r = client.post(f"/api/jobs/{raw}/send-email", json={"to": "jobs@acme.io"})
    assert r.status_code == 400 and "Prepare" in r.json()["detail"]
    jid = _prepared(client, "capped")
    monkeypatch.setattr(settings, "daily_apply_cap", 0)
    r = client.post(f"/api/jobs/{jid}/send-email", json={"to": "jobs@acme.io"})
    assert r.status_code == 429 and "Daily limit" in r.json()["detail"] and FakeSMTP.sent == []


def test_failed_send_is_reported_and_nothing_is_recorded(client, monkeypatch):
    jid = _prepared(client, "fails")
    FakeSMTP.fail = OSError("connection reset")
    r = client.post(f"/api/jobs/{jid}/send-email", json={"to": "jobs@acme.io"})
    assert r.status_code == 502 and "Not sent: OSError: connection reset" in r.json()["detail"]
    with SessionLocal() as db:
        assert db.query(Application).filter_by(job_id=jid).count() == 0
    monkeypatch.setattr(settings, "gmail_app_password", "")
    FakeSMTP.fail = None
    r = client.post(f"/api/jobs/{jid}/send-email", json={"to": "jobs@acme.io"})
    assert r.status_code == 502 and "GMAIL_APP_PASSWORD" in r.json()["detail"] and FakeSMTP.sent == []


def test_send_followup_once_to_where_the_application_went(client):
    jid = _prepared(client, "fu")
    client.post(f"/api/jobs/{jid}/send-email", json={"to": "jobs@acme.io"})
    r = client.post(f"/api/jobs/{jid}/followup/send", json={"to": "jobs@acme.io"})
    assert r.status_code == 400 and "No follow-up drafted" in r.json()["detail"]
    with SessionLocal() as db:  # pretend it was applied days ago, then draft the follow-up
        a = db.query(Application).filter_by(job_id=jid).one()
        a.submitted_at = datetime.utcnow() - timedelta(days=5)
        db.commit()
    item = client.post(f"/api/jobs/{jid}/followup").json()
    assert item["followup"]["to"] == "jobs@acme.io"  # prefilled with the address the application went to
    item = client.post(f"/api/jobs/{jid}/followup/send", json={"to": "jobs@acme.io"}).json()
    assert item["followup"]["sent_at"]
    msg = FakeSMTP.sent[-1]
    assert msg["Subject"] == "Following up: AI Engineer application - Your Name" and not list(msg.iter_attachments())
    assert "Checking in." in msg.get_content()
    r = client.post(f"/api/jobs/{jid}/followup/send", json={"to": "jobs@acme.io"})
    assert r.status_code == 409 and len(FakeSMTP.sent) == 2
    with SessionLocal() as db:
        assert db.query(Application).filter_by(job_id=jid).one().notes == \
            "Emailed to jobs@acme.io; Follow-up emailed to jobs@acme.io"


def test_send_refuses_an_email_that_states_what_the_profile_doesnt(client):
    jid = _prepared(client, "inflated")
    with SessionLocal() as db:
        from app.models import Evaluation
        e = db.query(Evaluation).filter_by(job_id=jid).one()
        e.cover_letter_text = "Dear Hiring Team,\n\nI have over three years of experience."
        db.commit()
    r = client.post(f"/api/jobs/{jid}/send-email", json={"to": "jobs@acme.io"})
    assert r.status_code == 422 and "three years" in r.json()["detail"] and "Redo CV and email" in r.json()["detail"]
    assert FakeSMTP.sent == []


def test_old_followup_drafts_get_todays_signature(client, monkeypatch):
    profile = {"personal": {"first_name": "A", "last_name": "B", "email": "a@b.io", "github": "https://github.com/new"}}
    old = "Dear team,\n\nChecking in.\n\nBest regards,\nA B\na@b.io\nhttps://github.com/old\n"
    assert email_draft.resign(profile, old) == "Dear team,\n\nChecking in.\n\nBest regards,\nA B\na@b.io\nhttps://github.com/new\n"
    assert email_draft.resign(profile, "No sign-off here.").startswith("No sign-off here.\n\nBest regards,")
