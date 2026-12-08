import re
import zlib

from app.profile import load_profile
from app.tailor import tailor as tailor_mod


def _content_streams(pdf: bytes):
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            yield zlib.decompress(m.group(1))
        except zlib.error:
            yield m.group(1)


def test_tailor_writes_pdf_with_selectable_text(monkeypatch):
    profile = load_profile()
    project = profile["projects"][0]
    monkeypatch.setattr(tailor_mod, "ask_json", lambda *a, **k: {
        "summary": profile["summary"],
        "skills": profile["skills"][:3],
        "projects": [{"name": project["name"], "stack": project["stack"], "bullets": project["bullets"]}],
    })
    monkeypatch.setattr(tailor_mod, "ask", lambda *a, **k: " Short cover note. ")

    out = tailor_mod.tailor(profile, "Backend Engineer", "Acme", "Python and FastAPI.", job_id=1)

    assert out["cover_letter"] == "Short cover note."
    pdf = open(out["resume_path"], "rb").read()
    assert pdf.startswith(b"%PDF")
    # Selectable text = text drawn with fonts (BT ... Tj/TJ) plus a ToUnicode map for copy/search,
    # rather than the page being an image.
    assert b"/ToUnicode" in pdf
    assert any(b"BT" in s and (b"Tj" in s or b"TJ" in s) for s in _content_streams(pdf))


def test_resume_shows_github_and_project_links_from_the_profile_only():
    profile = load_profile()
    profile = {**profile, "personal": {**profile["personal"], "github": "github.com/you"},
               "projects": [{**profile["projects"][0], "link": "https://github.com/you/job-agent/"},
                            {"name": "Unlinked Project", "stack": [], "bullets": ["b"]}]}
    name = profile["projects"][0]["name"]
    out = {"summary": "s", "skills": [], "projects": [{"name": name, "stack": [], "bullets": ["b"]}]}
    html = tailor_mod.resume_html(profile, out)
    assert 'href="https://github.com/you"' in html and ">github.com/you<" in html
    assert 'href="https://github.com/you/job-agent/"' in html and ">github.com/you/job-agent<" in html
    # A project without a link in the profile gets none, even if the model's output names one.
    other = {"summary": "s", "skills": [], "projects": [{"name": profile["projects"][1]["name"], "stack": [],
                                                         "bullets": ["b"], "link": "https://evil.example"}]}
    assert "evil.example" not in tailor_mod.resume_html(profile, other)
