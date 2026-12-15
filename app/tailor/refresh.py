"""Remake every prepared CV after a profile change (new link, new degree, ...), keeping each job's email.

    python -m app.tailor.refresh

CVs already sent (application SUBMITTED) are left exactly as sent. CVs whose tailored content is saved
(job_<id>.json) are just redrawn: no AI call. Older ones are tailored
again (one AI call each); the previous PDF is copied to output/resumes/old/ first. Stops at a used-up
daily quota: run it again later and it carries on where it stopped.
"""
import shutil
import time
from pathlib import Path

from sqlalchemy import select

from ..config import settings
from ..db import SessionLocal
from ..models import Evaluation, Job
from ..profile import load_profile, profile_for_jd
from .tailor import render_resume, saved_content, tailor

PAUSE_S = 6  # between AI calls, to stay under free-tier per-minute limits


def refresh(pause: float = PAUSE_S) -> dict:
    profile = load_profile()
    old_dir = Path(settings.output_dir) / "resumes" / "old"
    done, redrawn, failed, left = [], [], [], []
    with SessionLocal() as db:
        rows = db.execute(select(Job, Evaluation).join(Evaluation, Evaluation.job_id == Job.id)
                          .where(Evaluation.tailored_resume_path.is_not(None), Evaluation.status != "SUBMITTED")
                          .order_by(Job.id)).all()
        stopped = False
        for i, (j, e) in enumerate(rows):
            label = f"{j.id} {j.company} - {j.role_title.strip()}"
            if stopped:
                left.append(label)
                continue
            content = saved_content(j.id)
            if content is not None:  # already tailored with saved content: just redraw it
                e.tailored_resume_path = render_resume(profile_for_jd(profile, j.jd_raw, j.location or ""),
                                                       content, j.id)
                redrawn.append(label)
                continue
            old = Path(e.tailored_resume_path)
            if old.is_file() and not (old_dir / old.name).exists():
                old_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(old, old_dir / old.name)  # keep the CV that may already have been sent
            try:
                t = tailor(profile, j.role_title, j.company, j.jd_raw, j.id, location=j.location or "",
                           cover_letter=e.cover_letter_text or None)
            except Exception as err:
                msg = str(err)
                if "Daily quota" in msg:
                    stopped = True
                    left.append(label)
                    print(f"Stopped: {msg}")
                    continue
                failed.append(f"{label}: {msg[:200]}")
                continue
            e.tailored_resume_path, e.cover_letter_text = t["resume_path"], t["cover_letter"]
            db.commit()
            done.append(label)
            print(f"[{len(done)}] new CV: {label}", flush=True)
            if i < len(rows) - 1:
                time.sleep(pause)
        db.commit()
    return {"retailored": done, "redrawn": redrawn, "failed": failed, "left": left}


if __name__ == "__main__":
    r = refresh()
    print(f"\nTailored again: {len(r['retailored'])}, redrawn: {len(r['redrawn'])}, "
          f"failed: {len(r['failed'])}, left for later: {len(r['left'])}")
    for f in r["failed"]:
        print("  failed:", f)
    for f in r["left"]:
        print("  left:", f)
