from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.api as api
import app.followup as followup
import app.main as main
from app.config import settings
from app.db import SessionLocal
from app.models import Application, Evaluation, Job


def _job(title="AI Engineer", jd="Build LLM features. Send your CV to jobs@acme.io"):
    with SessionLocal() as db:
        j = Job(source="greenhouse", external_job_id=title, company="acme", role_title=title, location="Kochi",
                jd_raw=jd, apply_url="https://example.com/job", ats_platform="greenhouse")
        db.add(j)
        db.commit()
        return j.id


def _fake_tailor(profile, title, company, jd, job_id, **k):
    pdf = Path(settings.output_dir) / "resumes" / f"job_{job_id}.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"%PDF-1.4 tailored")
    return {"resume_path": str(pdf), "cover_letter": "Dear Hiring Team,\n\nI'd like to apply."}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(api, "score_job", lambda p, t, jd, **k: {"score": 62, "missing_skills": ["Go"],
                                                             "dealbreakers": [], "rationale": "Decent fit."})
    monkeypatch.setattr(api, "tailor", _fake_tailor)
    monkeypatch.setattr(followup, "ask", lambda system, user, **k: "Dear Hiring Team,\n\nChecking in on my application.")
    return TestClient(main.app)


def _by_id(c, jid):
    return next(x for x in c.get("/api/jobs").json() if x["id"] == jid)


def test_new_job_is_listed_unscored(client):
    jid = _job()
    item = _by_id(client, jid)
    assert item["stage"] == "new" and item["score"] is None and item["prepared"] is False
    assert item["email"] is None and item["followup"] is None and item["posting_url"] == "https://example.com/job"


def test_prepare_scores_tailors_and_drafts_email_even_below_cutoff(client):
    jid = _job()
    item = client.post(f"/api/jobs/{jid}/prepare").json()
    assert item["score"] == 62 and item["stage"] == "ready" and item["prepared"]
    assert item["email"]["to"] == "jobs@acme.io"
    assert item["email"]["subject"] == "Application for AI Engineer - Your Name"  # tests use profile.example.json
    assert item["email"]["body"].startswith("Dear Hiring Team,") and "Best regards," in item["email"]["body"]
    pdf = client.get(item["resume_url"])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and "inline" in pdf.headers["content-disposition"]


def test_prepare_reports_guard_failure_but_keeps_score(client, monkeypatch):
    jid = _job()
    monkeypatch.setattr(api, "tailor", lambda *a, **k: (_ for _ in ()).throw(ValueError("invented skill: Rust")))
    r = client.post(f"/api/jobs/{jid}/prepare")
    assert r.status_code == 422 and "invented skill" in r.json()["detail"]
    item = _by_id(client, jid)
    assert item["score"] == 62 and item["stage"] == "ready" and not item["prepared"]  # 60-74: To apply, unprepared


def test_prepare_reports_provider_errors_readably(client, monkeypatch):
    jid = _job()
    monkeypatch.setattr(api, "tailor", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("openai API error 503: high demand")))
    r = client.post(f"/api/jobs/{jid}/prepare")
    assert r.status_code == 502 and r.json()["detail"].startswith("Preparing failed: RuntimeError:") and "503" in r.json()["detail"]
    assert _by_id(client, jid)["score"] == 62  # score kept


def test_prepare_never_shows_an_empty_error(client, monkeypatch):
    jid = _job()
    monkeypatch.setattr(api, "tailor", lambda *a, **k: (_ for _ in ()).throw(NotImplementedError()))
    r = client.post(f"/api/jobs/{jid}/prepare")
    assert r.json()["detail"] == "Preparing failed: NotImplementedError (see the server terminal)"


def test_applied_undo_reject_restore(client):
    jid = _job()
    client.post(f"/api/jobs/{jid}/prepare")
    assert client.post(f"/api/jobs/{jid}/reject").json()["stage"] == "rejected"
    assert client.post(f"/api/jobs/{jid}/restore").json()["stage"] == "ready"
    item = client.post(f"/api/jobs/{jid}/applied").json()
    assert item["stage"] == "applied" and item["applied_at"] and item["status"] == "SUBMITTED"
    due = datetime.fromisoformat(item["followup"]["due_at"].rstrip("Z"))
    assert due - datetime.fromisoformat(item["applied_at"].rstrip("Z")) == timedelta(days=3)
    assert item["followup"]["body"] is None
    assert client.post(f"/api/jobs/{jid}/applied").status_code == 409
    assert client.post(f"/api/jobs/{jid}/reject").status_code == 409
    assert client.delete(f"/api/jobs/{jid}/applied").json()["stage"] == "ready"


def test_mark_applied_works_for_unscored_jobs(client):
    jid = _job()
    assert client.post(f"/api/jobs/{jid}/applied").json()["stage"] == "applied"
    assert client.post(f"/api/jobs/{jid}/reject").status_code == 400


def _applied(jid, days_ago):
    with SessionLocal() as db:
        db.add(Application(job_id=jid, submitted_at=datetime.utcnow() - timedelta(days=days_ago)))
        db.commit()


def test_followups_drafted_only_after_three_days(client):
    old, recent = _job("Old Role"), _job("Recent Role")
    _applied(old, days_ago=3.1)
    _applied(recent, days_ago=1)
    assert client.post("/api/followups/run").json() == {"drafted": 1}
    item = _by_id(client, old)
    assert item["stage"] == "followup"
    assert item["followup"]["body"].startswith("Dear Hiring Team,") and "Best regards," in item["followup"]["body"]
    assert item["followup"]["subject"].startswith("Following up: Old Role application - ")
    assert _by_id(client, recent)["followup"]["body"] is None
    assert client.post("/api/followups/run").json() == {"drafted": 0}  # never drafted twice

    assert client.post(f"/api/jobs/{old}/followup-sent").json()["stage"] == "applied"
    assert client.post(f"/api/jobs/{old}/followup").status_code == 409  # already sent


def test_followup_on_demand_and_failures_retry(client, monkeypatch):
    jid = _job()
    _applied(jid, days_ago=0)
    assert client.post(f"/api/jobs/{jid}/followup").json()["stage"] == "followup"  # early, on request

    other = _job("Other Role")
    _applied(other, days_ago=5)
    monkeypatch.setattr(followup, "ask", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("429 quota")))
    with SessionLocal() as db:
        assert followup.generate_due_followups(db) == 0  # failure is logged, not raised
    assert _by_id(client, other)["followup"]["body"] is None  # retried next round


def test_followup_prompt_uses_profile_and_job(monkeypatch):
    seen = {}
    monkeypatch.setattr(followup, "ask", lambda system, user, **k: seen.update(system=system, user=user) or "Hi.")
    j = Job(source="x", external_job_id="1", company="acme", role_title="AI Engineer", apply_url="u",
            ats_platform="greenhouse", jd_raw="Claude Code experience")
    followup.draft_followup({"personal": {"first_name": "A", "last_name": "B"}, "skills": [],
                             "conditional_skills": [{"skill": "X", "only_if_jd_mentions": ["claude code"]}]},
                            j, datetime(2026, 11, 20))
    assert "AI Engineer at acme" in seen["user"] and "20 November 2026" in seen["user"]
    assert '"X"' in seen["user"] and "only_if_jd_mentions" not in seen["user"]  # conditional skills resolved
    assert "No claims beyond the profile" in seen["system"]


def test_settings_endpoint(client):
    s = client.get("/api/settings").json()
    assert s["min_score"] == settings.min_score and s["followup_days"] == 3
