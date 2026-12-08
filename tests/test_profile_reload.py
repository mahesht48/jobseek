"""Editing profile.json takes effect on the next request, without restarting the server."""
import json
import os

from app import profile
from app.config import settings


def test_profile_is_reread_after_an_edit(tmp_path, monkeypatch):
    path = tmp_path / "profile.json"
    path.write_text(json.dumps({"personal": {"linkedin": "https://linkedin.com/in/old"}, "skills": []}))
    monkeypatch.setattr(settings, "profile_path", str(path))
    assert profile.load_profile()["personal"]["linkedin"].endswith("/old")
    assert profile.load_profile() is profile.load_profile()  # unchanged file: still cached

    path.write_text(json.dumps({"personal": {"linkedin": "https://linkedin.com/in/new"}, "skills": []}))
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))  # make sure the timestamp moves
    assert profile.load_profile()["personal"]["linkedin"].endswith("/new")
