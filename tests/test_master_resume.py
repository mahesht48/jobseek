"""The general CV: every profile skill (grouped), every project, all education; no AI call."""
from pathlib import Path

from app.config import settings
from app.profile import load_profile
from app.tailor import master


def test_master_resume_has_everything_from_the_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "output_dir", str(tmp_path))
    seen = {}
    monkeypatch.setattr(master, "render_pdf", lambda html, path: seen.update(html=html, path=path))
    p = load_profile()
    path = master.master_resume(p)
    h = seen["html"]
    assert Path(path).name.endswith("_Resume.pdf") and path == seen["path"]
    for cat, skills in p["skill_categories"].items():
        assert f"<b>{cat.replace('&', '&amp;')}</b>" in h
    assert all(s.replace("&", "&amp;") in h for s in p["skills"])
    assert all(pr["name"] in h for pr in p["projects"]) and all(e["school"] in h for e in p["education"])
    assert all(c["skill"] not in h for c in p.get("conditional_skills", []))
