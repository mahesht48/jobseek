import inspect

from app.apply import greenhouse, run
from app.db import SessionLocal
from app.models import Application, Evaluation, Job


def _make(platform="greenhouse", status="PENDING_REVIEW", unresolved=()):
    with SessionLocal() as db:
        job = Job(source=platform, external_job_id=f"x{platform}{status}", company="acme", role_title="Backend",
                  apply_url="https://example.com/apply", ats_platform=platform)
        db.add(job)
        db.flush()
        ev = Evaluation(job_id=job.id, match_score=90, status=status, unresolved_fields=list(unresolved),
                        tailored_resume_path="resume.pdf")
        db.add(ev)
        db.commit()
        return ev.id


def _ev(eid):
    with SessionLocal() as db:
        return db.get(Evaluation, eid)


def test_filler_never_blocks_on_stdin():
    assert "input(" not in inspect.getsource(greenhouse)


def test_cli_saves_result_before_waiting_and_never_submits(monkeypatch):
    eid = _make()
    seen = {}

    def fake_apply(url, profile, resume, job_id, submit=False, wait_for_close=False, on_filled=None):
        seen.update(submit=submit, wait=wait_for_close, resume=resume)
        res = {"status": "NEEDS_MANUAL", "unresolved": ["Salary expectations"], "screenshot": "s.png"}
        on_filled(res)
        seen["status_while_open"] = _ev(eid).status  # what /review sees before the tab is closed
        return res

    monkeypatch.setattr(run.greenhouse, "apply", fake_apply)
    assert run.main([str(eid)]) == 0
    assert seen == {"submit": False, "wait": True, "resume": "resume.pdf", "status_while_open": "NEEDS_MANUAL"}
    ev = _ev(eid)
    assert ev.status == "NEEDS_MANUAL" and ev.unresolved_fields == ["Salary expectations"]


def test_cli_refuses_what_it_cannot_fill(monkeypatch):
    monkeypatch.setattr(run.greenhouse, "apply", lambda *a, **k: (_ for _ in ()).throw(AssertionError("called")))
    assert run.main([str(_make(platform="lever"))]) == 1
    assert run.main([str(_make(status="SUBMITTED"))]) == 1
    assert run.main(["999"]) == 1
    assert run.main([]) == 2 and run.main(["abc"]) == 2


def test_record_result_transitions():
    eid = _make(status="NEEDS_MANUAL", unresolved=["CAPTCHA present"])
    with SessionLocal() as db:
        ev = db.get(Evaluation, eid)
        run.record_result(db, ev, {"status": "DRY_RUN", "unresolved": [], "screenshot": "s.png"})
        assert (ev.status, ev.unresolved_fields) == ("PENDING_REVIEW", [])
        run.record_result(db, ev, {"status": "SUBMITTED", "unresolved": [], "screenshot": "s.png"})
        assert ev.status == "SUBMITTED"
        assert db.query(Application).one().screenshot_path == "s.png"
