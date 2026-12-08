import csv
import io
from datetime import datetime

from fastapi.testclient import TestClient

import app.main as main
from app.db import SessionLocal
from app.models import Application, Evaluation, Job


def _seed():
    with SessionLocal() as db:
        def job(i, title):
            j = Job(source="greenhouse", external_job_id=f"a{i}", company=f"co{i}", role_title=title,
                    location="Bengaluru", apply_url=f"https://example.com/{i}", ats_platform="greenhouse")
            db.add(j)
            db.flush()
            return j

        new = job(1, "Unscored Role")
        rej = job(2, "Rejected Role")
        sub = job(3, "Submitted Role")
        db.add(Evaluation(job_id=rej.id, match_score=55, status="REJECTED", rationale="Needs Go.",
                          missing_skills=["Go"], dealbreakers=["7+ years"]))
        db.add(Evaluation(job_id=sub.id, match_score=88, status="SUBMITTED", rationale="Strong fit."))
        db.add(Application(job_id=sub.id, submitted_at=datetime(2026, 11, 20, 10, 30)))
        db.commit()
        return new.id


def test_applications_page_lists_everything_best_first():
    _seed()
    c = TestClient(main.app)
    page = c.get("/applications").text
    assert page.index("Submitted Role") < page.index("Rejected Role") < page.index("Unscored Role")
    assert "20 Nov 2026" in page and "Not scored yet" in page and "Needs Go." in page and "7+ years" in page
    assert ">All<span class=\"n\">3<" in page

    only = c.get("/applications?status=REJECTED").text
    assert "Rejected Role" in only and "Submitted Role" not in only and "Unscored Role" not in only


def test_applications_csv():
    _seed()
    r = TestClient(main.app).get("/applications.csv")
    assert r.headers["content-type"].startswith("text/csv")
    assert 'filename="applications.csv"' in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert [x["role"] for x in rows] == ["Submitted Role", "Rejected Role", "Unscored Role"]
    assert rows[0]["applied_at"] == "2026-11-20 10:30" and rows[0]["status"] == "Submitted"
    assert rows[1]["dealbreakers"] == "7+ years" and rows[2]["score"] == ""
