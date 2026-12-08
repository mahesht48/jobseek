"""Scoring bands: 75+ auto-prepared, 60-74 'To apply' with a Prepare button, below 60 'Not a fit'."""
from fastapi.testclient import TestClient

import app.main as main
from app.db import SessionLocal
from app.models import Job

SCORES = {"Strong": 75, "Borderline": 60, "Middle": 74, "Weak": 59}


def test_evaluate_bands(monkeypatch):
    with SessionLocal() as db:
        for title in SCORES:
            db.add(Job(source="greenhouse", external_job_id=title, company="acme", role_title=title,
                       apply_url="https://example.com", ats_platform="greenhouse", jd_raw="jd"))
        db.commit()
    tailored = []
    monkeypatch.setattr(main, "score_job", lambda p, title, jd, **k: {"score": SCORES[title]})
    monkeypatch.setattr(main, "tailor", lambda p, title, c, jd, jid, **k: tailored.append(title) or
                        {"resume_path": "x.pdf", "cover_letter": "Hi"})
    c = TestClient(main.app)
    c.post("/evaluate?limit=10")
    stages = {j["role"]: j["stage"] for j in c.get("/api/jobs").json()}
    assert tailored == ["Strong"]  # only 75+ spends tailoring calls
    assert stages == {"Strong": "ready", "Middle": "ready", "Borderline": "ready", "Weak": "rejected"}
    s = c.get("/api/settings").json()
    assert (s["min_score"], s["auto_prepare_score"]) == (60, 75)


def test_evaluate_keeps_scores_when_a_later_job_fails(monkeypatch):
    with SessionLocal() as db:
        for title in ("Strong", "Weak", "Middle"):
            db.add(Job(source="greenhouse", external_job_id=title, company="acme", role_title=title,
                       apply_url="https://example.com", ats_platform="greenhouse", jd_raw="jd"))
        db.commit()

    def score(p, title, jd, **k):
        if title == "Middle":
            raise RuntimeError("quota")
        return {"score": SCORES[title]}

    monkeypatch.setattr(main, "score_job", score)
    monkeypatch.setattr(main, "tailor", lambda *a, **k: (_ for _ in ()).throw(ValueError("invented skill")))
    c = TestClient(main.app, raise_server_exceptions=False)
    assert c.post("/evaluate?limit=10").status_code == 500
    jobs = {j["role"]: j for j in c.get("/api/jobs").json()}
    assert jobs["Strong"]["score"] == 75 and not jobs["Strong"]["prepared"]  # tailoring failed, score kept
    assert jobs["Weak"]["stage"] == "rejected" and jobs["Middle"]["score"] is None
