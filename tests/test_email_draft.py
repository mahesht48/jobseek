from email import message_from_bytes
from email.policy import default as default_policy

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.apply import email_draft
from app.config import settings
from app.db import SessionLocal
from app.models import Evaluation, Job

PROFILE = {"personal": {"first_name": "Mahesh", "last_name": "T", "email": "me@example.com", "phone": "+91 1",
                        "linkedin": "https://linkedin.com/in/x", "github": "https://github.com/x"}}


@pytest.mark.parametrize("jd, expected", [
    ("Interested? Send your CV to careers@acme.io today.", "careers@acme.io"),
    ("To apply, email jobs@acme.co.in with your resume.", "jobs@acme.co.in"),
    ("For accommodations contact accommodations@acme.io during the application.", None),
    ("Read our policy: privacy@acme.io. Apply via the form.", None),
    ("Questions about the team? Write to alex@acme.io.", None),  # no applying context
    ("No emails here.", None),
])
def test_application_address(jd, expected):
    assert email_draft.application_address(jd) == expected


def test_build_message(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "gmail_address", "me@gmail.com")
    pdf = tmp_path / "job_7.pdf"
    pdf.write_bytes(b"%PDF-1.4 resume")
    msg = email_draft.build_message(PROFILE, " AI Engineer ", "acme", "Dear team, I'd like to apply.", str(pdf),
                                    "careers@acme.io")
    assert msg["From"] == "Mahesh T <me@gmail.com>" and msg["To"] == "careers@acme.io"
    assert msg["Subject"] == "Application for AI Engineer - Mahesh T"
    body = msg.get_body(("plain",)).get_content()
    assert "I'd like to apply." in body and "+91 1" in body and "linkedin.com/in/x" in body
    att = next(msg.iter_attachments())
    assert att.get_filename() == "Mahesh_T_Resume.pdf" and att.get_content() == b"%PDF-1.4 resume"
    assert "To" not in email_draft.build_message(PROFILE, "AI Engineer", "acme", "x", str(pdf), None)


class FakeIMAP:
    instances = []

    def __init__(self, host, ssl_context=None, timeout=None):
        self.host, self.appended, self.logged_in = host, [], None
        FakeIMAP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, password):
        self.logged_in = (user, password)

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\Drafts \\HasNoChildren) "/" "[Gmail]/Drafts"']

    def append(self, folder, flags, date, data):
        self.appended.append((folder, flags, data))
        return "OK", [b"APPEND completed"]


@pytest.fixture
def gmail(monkeypatch):
    FakeIMAP.instances = []
    monkeypatch.setattr(email_draft.imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(settings, "gmail_address", "me@gmail.com")
    monkeypatch.setattr(settings, "gmail_app_password", "abcd efgh ijkl mnop")
    return FakeIMAP


def test_save_draft_appends_to_drafts_folder_and_never_sends(gmail, tmp_path):
    pdf = tmp_path / "r.pdf"
    pdf.write_bytes(b"%PDF")
    email_draft.save_draft(email_draft.build_message(PROFILE, "Role", "co", "note", str(pdf), None))
    imap = gmail.instances[0]
    assert imap.host == "imap.gmail.com" and imap.logged_in == ("me@gmail.com", "abcdefghijklmnop")
    folder, flags, data = imap.appended[0]
    assert folder == '"[Gmail]/Drafts"' and flags == r"(\Draft)"
    assert message_from_bytes(data, policy=default_policy)["Subject"] == "Application for Role - Mahesh T"
    assert not hasattr(imap, "sendmail")


def test_save_draft_requires_credentials(monkeypatch):
    monkeypatch.setattr(settings, "gmail_app_password", "")
    with pytest.raises(RuntimeError, match="GMAIL_APP_PASSWORD"):
        email_draft.save_draft(None)


def _seed_eval(tmp_path, cover="Cover note.", jd="Send your resume to hiring@acme.io"):
    pdf = tmp_path / "job.pdf"
    pdf.write_bytes(b"%PDF")
    with SessionLocal() as db:
        j = Job(source="greenhouse", external_job_id="e1", company="acme", role_title="AI Engineer", jd_raw=jd,
                apply_url="https://example.com/1", ats_platform="greenhouse")
        db.add(j)
        db.flush()
        e = Evaluation(job_id=j.id, match_score=90, status="PENDING_REVIEW", cover_letter_text=cover,
                       tailored_resume_path=str(pdf))
        db.add(e)
        db.commit()
        return e.id


def test_draft_email_route(gmail, tmp_path):
    eid = _seed_eval(tmp_path)
    c = TestClient(main.app)
    page = c.post(f"/review/{eid}/draft-email").text
    assert "draft saved in Gmail Drafts to hiring@acme.io" in page and "Gmail draft saved" in page
    assert len(gmail.instances[0].appended) == 1
    with SessionLocal() as db:
        ev = db.get(Evaluation, eid)
        assert ev.email_to == "hiring@acme.io" and ev.email_drafted_at and ev.status == "PENDING_REVIEW"
    assert "already saved" in c.post(f"/review/{eid}/draft-email").text  # no duplicate drafts
    assert len(gmail.instances) == 1
    assert "Gmail draft" in c.get("/applications").text
    assert "hiring@acme.io" in c.get("/applications.csv").text


def test_draft_email_route_refusals(gmail, tmp_path, monkeypatch):
    c = TestClient(main.app)
    eid = _seed_eval(tmp_path, cover=None)
    assert "needs a tailored resume and cover note first" in c.post(f"/review/{eid}/draft-email").text
    with SessionLocal() as db:
        db.get(Evaluation, eid).cover_letter_text = "Note."
        db.commit()
    monkeypatch.setattr(settings, "gmail_app_password", "")
    assert "Gmail draft not saved: Set GMAIL_ADDRESS" in c.post(f"/review/{eid}/draft-email").text
    assert gmail.instances == []
