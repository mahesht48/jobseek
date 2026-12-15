"""The general CV: the featured (else every) profile skill, grouped; the featured (else every) project; all
education; no AI call."""
from pathlib import Path

from app.config import settings
from app.profile import load_profile
from app.tailor import master


def test_master_resume_has_everything_from_the_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "output_dir", str(tmp_path))
    seen = {}
    monkeypatch.setattr(master, "render_pdf", lambda html, path, **k: seen.update(html=html, path=path))
    p = load_profile()
    path = master.master_resume(p)
    h = seen["html"]
    assert Path(path).name.endswith("_Resume.pdf") and path == seen["path"]
    shown = [s for s in p.get("featured_skills") or p["skills"] if s in p["skills"]]
    for cat, skills in p["skill_categories"].items():
        if any(s in shown for s in skills):
            assert f"<b>{cat.replace('&', '&amp;')}:</b>" in h
    assert all(s.replace("&", "&amp;") in h for s in shown)
    projects = p.get("featured_projects") or [pr["name"] for pr in p["projects"]]
    assert all(name in h for name in projects) and all(e["school"] in h for e in p["education"])
    assert all(c["skill"] not in h for c in p.get("conditional_skills", []))
