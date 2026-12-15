"""Remaking every prepared CV after a profile change: redraw saved content, re-tailor old CVs (keeping
their email and a copy of the old PDF), stop at a used-up daily quota."""
from pathlib import Path

from app.config import settings
from app.db import SessionLocal
from app.models import Evaluation, Job
from app.tailor import refresh as refresh_mod
from app.tailor import tailor as tailor_mod

CONTENT = {"headline": "AI Engineer", "summary": "S", "skills": ["Python"], "projects": []}


def _job(db, n, jd, pdf):
    j = Job(source="t", external_job_id=str(n), company=f"Co{n}", role_title="AI Engineer", jd_raw=jd,
            apply_url="https://x", ats_platform="t")
    db.add(j)
    db.flush()
    db.add(Evaluation(job_id=j.id, match_score=80, tailored_resume_path=pdf, cover_letter_text=f"Email {n}"))
    return j.id


def test_refresh_redraws_retailors_and_stops_at_quota(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "output_dir", str(tmp_path))
    drawn = {}
    monkeypatch.setattr(tailor_mod, "render_pdf", lambda html, path, **k: (Path(path).write_text("new"),
                                                                      drawn.__setitem__(Path(path).name, html)))

    def fake_ask_json(system, prompt, **k):
        if "QUOTA" in prompt:
            raise RuntimeError("Daily quota used up for gemini (20/day).")
        return dict(CONTENT)

    monkeypatch.setattr(tailor_mod, "ask_json", fake_ask_json)
    monkeypatch.setattr(tailor_mod, "ask", lambda *a, **k: (_ for _ in ()).throw(AssertionError("email kept")))

    resumes = tmp_path / "resumes"
    resumes.mkdir()
    with SessionLocal() as db:
        a = _job(db, 1, "Python.", str(resumes / "job_1.pdf"))
        b = _job(db, 2, "Python.", str(resumes / "job_2.pdf"))
        c = _job(db, 3, "QUOTA", str(resumes / "job_3.pdf"))
        db.commit()
    (resumes / f"job_{a}.json").write_text('{"headline": "AI Engineer", "summary": "S", "skills": ["Python"], '
                                           '"projects": []}')
    for n in (a, b, c):
        (resumes / f"job_{n}.pdf").write_text("old")

    r = refresh_mod.refresh(pause=0)
    assert len(r["redrawn"]) == 1 and len(r["retailored"]) == 1 and len(r["left"]) == 1 and not r["failed"]
    assert (resumes / f"job_{a}.pdf").read_text() == "new" and (resumes / f"job_{b}.pdf").read_text() == "new"
    assert (resumes / "old" / f"job_{b}.pdf").read_text() == "old"  # the CV that may have been sent is kept
    assert (resumes / f"job_{b}.json").is_file()  # saved now: next time it's only redrawn
    assert (resumes / f"job_{c}.pdf").read_text() == "old"  # untouched until the quota allows
    assert "linkedin" in drawn[f"job_{a}.pdf"].lower()  # drawn with the current profile
    with SessionLocal() as db:
        assert db.query(Evaluation).filter_by(job_id=b).one().cover_letter_text == "Email 2"

    # A CV that was already sent stays exactly as sent.
    with SessionLocal() as db:
        sent = _job(db, 4, "Python.", str(resumes / "job_4.pdf"))
        db.query(Evaluation).filter_by(job_id=sent).one().status = "SUBMITTED"
        db.commit()
    (resumes / f"job_{sent}.pdf").write_text("sent")
    (resumes / f"job_{sent}.json").write_text('{"headline": "AI Engineer", "summary": "S", "skills": [], "projects": []}')

    # Later run: the quota is back, and the two done ones are only redrawn (no AI call).
    monkeypatch.setattr(tailor_mod, "ask_json", lambda *a, **k: dict(CONTENT))
    r = refresh_mod.refresh(pause=0)
    assert len(r["redrawn"]) == 2 and len(r["retailored"]) == 1 and not r["left"]
    assert (resumes / f"job_{sent}.pdf").read_text() == "sent"
