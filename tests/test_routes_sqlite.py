"""Every route against the SQLite default, with network, LLM and browser calls mocked."""
import sys
from pathlib import Path

from fastapi.testclient import TestClient

import app.main as main
from app.config import settings
from app.db import SessionLocal
from app.models import Application, Evaluation, Job

SCORES = {"Backend Engineer": 95, "AI Engineer": 91, "Full Stack Developer": 88}


def _job(source, jid, title, location):
    return {
        "source": source, "external_job_id": jid, "company": "acme" if source == "greenhouse" else "beta",
        "role_title": title, "location": location, "jd_raw": "Python, FastAPI.",
        "apply_url": f"https://example.com/{jid}", "ats_platform": source,
    }


def _fake_tailor(profile, title, company, jd, job_id, **k):
    pdf = Path(settings.output_dir) / "resumes" / f"job_{job_id}.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"%PDF-1.4 test")
    return {"resume_path": str(pdf), "cover_letter": "Hi."}


def _section(page, heading):
    """HTML between an <h2> containing `heading` and the next <h2> (or </main>)."""
    rest = page.split(heading, 1)[1]
    return rest.split("<h2>", 1)[0].split("</main>", 1)[0]


def _status(eid):
    with SessionLocal() as db:
        return db.get(Evaluation, eid).status


def test_all_routes_on_sqlite(monkeypatch):
    assert settings.database_url.startswith("sqlite:///")
    monkeypatch.setattr(main, "fetch_greenhouse", lambda token: [
        _job("greenhouse", "g1", "Backend Engineer", "Remote - India"),
        _job("greenhouse", "g2", "Backend Engineer Intern", "Remote"),  # excluded title word
        _job("greenhouse", "g3", "Full Stack Developer", "Bangalore"),
    ])
    monkeypatch.setattr(main, "fetch_lever", lambda slug: [_job("lever", "l1", "AI Engineer", "Kochi")])
    monkeypatch.setattr(main, "score_job", lambda profile, title, jd, **k: {
        "score": SCORES[title], "missing_skills": ["Go"], "rationale": f"Rationale for {title}."})
    monkeypatch.setattr(main, "tailor", _fake_tailor)
    monkeypatch.setattr(settings, "daily_apply_cap", 1)
    launched = []
    monkeypatch.setattr(main.subprocess, "Popen", lambda args, **kw: launched.append(args))
    c = TestClient(main.app)

    assert c.post("/ingest").json() == {"fetched": 4, "new_after_filter": 3}
    assert c.post("/ingest").json() == {"fetched": 4, "new_after_filter": 0}  # dedup
    assert len(c.post("/evaluate?limit=10").json()) == 3
    assert c.post("/evaluate").json() == []  # nothing left to evaluate

    with SessionLocal() as db:
        ids = {j.role_title: e.id for e, j in db.execute(main.select(Evaluation, Job).join(Job)).all()}
    backend, ai, fullstack = ids["Backend Engineer"], ids["AI Engineer"], ids["Full Stack Developer"]

    # Pending section: best score first, PDF link, missing skills, rationale, three buttons per card
    r = c.get("/review")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    page = r.text
    assert "Needs manual completion" not in page
    assert page.index("Backend Engineer") < page.index("AI Engineer") < page.index("Full Stack Developer")
    assert f'href="/evaluations/{backend}/resume"' in page
    assert ">Go<" in page and "Rationale for AI Engineer." in page
    for action in ("approve", "submitted", "reject"):
        assert f'action="/review/{backend}/{action}"' in page

    pdf = c.get(f"/evaluations/{backend}/resume")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert c.get("/evaluations/9999/resume").status_code == 404

    # Approve launches the dry-run CLI and returns at once; never anything that could submit
    r = c.post(f"/review/{backend}/approve", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/review?msg=")
    assert launched == [[sys.executable, "-m", "app.apply.run", str(backend)]]
    assert "browser opened" in c.post(f"/review/{backend}/approve").text
    assert "filler not built yet" in c.post(f"/review/{ai}/approve").text  # lever: not launched
    assert len(launched) == 2 and _status(backend) == "PENDING_REVIEW"

    # A NEEDS_MANUAL result lands in the second section with its unresolved fields
    monkeypatch.setattr(main.greenhouse, "apply", lambda url, profile, resume, job_id, submit=False: {
        "status": "NEEDS_MANUAL", "unresolved": ["Salary expectations", "CAPTCHA present"], "screenshot": "s.png"})
    assert c.post(f"/evaluations/{fullstack}/apply").json()["status"] == "NEEDS_MANUAL"
    manual = _section(c.get("/review").text, "Needs manual completion (1)")
    assert "Full Stack Developer" in manual and "Salary expectations" in manual and "CAPTCHA present" in manual
    assert f'action="/review/{fullstack}/submitted"' in manual and f'action="/review/{fullstack}/reject"' in manual
    assert "/approve" not in manual

    # Mark submitted from either section creates the Application and leaves the queue
    page = c.post(f"/review/{fullstack}/submitted").text
    assert "marked submitted" in page and "Needs manual completion" not in page
    assert _status(fullstack) == "SUBMITTED"
    assert c.post(f"/evaluations/{backend}/apply?submit=true").status_code == 429  # cap counts manual submits
    assert "marked submitted" in c.post(f"/review/{backend}/submitted").text
    assert "not in a reviewable state" in c.post(f"/review/{backend}/submitted").text

    assert "rejected" in c.post(f"/review/{ai}/reject").text
    assert "Nothing pending" in c.get("/review").text and _status(ai) == "REJECTED"

    with SessionLocal() as db:
        apps = db.query(Application).all()
        assert {a.job_id for a in apps} == {db.get(Evaluation, backend).job_id, db.get(Evaluation, fullstack).job_id}
        assert all(a.submitted_at is not None and a.screenshot_path is None for a in apps)
