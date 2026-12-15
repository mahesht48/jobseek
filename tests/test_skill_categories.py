"""Skills written as categories in profile.json: flat list for scoring/guard, grouped lines on the CV."""
import copy

from app.profile import group_skills, load_profile, normalize_skills, profile_for_jd
from app.tailor import tailor as tailor_mod

CATS = {
    "Programming Languages": ["Python", "JavaScript"],
    "Web Development": ["Django", "ReactJS"],
    "Tools": ["Git", "Postman"],
}


def test_normalize_flattens_categories_and_keeps_them():
    p = normalize_skills({"skills": copy.deepcopy(CATS)})
    assert p["skills"] == ["Python", "JavaScript", "Django", "ReactJS", "Git", "Postman"]
    assert p["skill_categories"] == CATS
    assert normalize_skills({"skills": ["Python"]}) == {"skills": ["Python"]}  # flat list still works


def test_example_profile_loads_with_categories():
    p = load_profile()  # tests use profile.example.json
    assert isinstance(p["skills"], list) and "Python" in p["skills"] and "skill_categories" in p


def test_group_skills_keeps_category_order_and_relevance_order():
    p = normalize_skills({"skills": copy.deepcopy(CATS)})
    chosen = ["ReactJS", "Python", "Postman", "django", "Kotlin"]
    assert group_skills(p, chosen) == [
        ("Programming Languages", ["Python"]),
        ("Web Development", ["ReactJS", "django"]),  # most relevant first within a category
        ("Tools", ["Postman"]),
        ("Other", ["Kotlin"]),  # not in any category (the guard would normally reject it first)
    ]
    assert group_skills({"skills": ["Python"]}, ["Python"]) == [("", ["Python"])]  # no categories: one plain line


def test_conditional_skill_goes_to_its_category():
    profile = {"skills": copy.deepcopy(CATS), "conditional_skills": [
        {"skill": "AI-Assisted Development (Claude Code)", "category": "Tools", "only_if_jd_mentions": ["claude code"]}]}
    p = profile_for_jd(profile, "We use Claude Code daily.")
    assert "AI-Assisted Development (Claude Code)" in p["skills"]
    assert p["skill_categories"]["Tools"][-1] == "AI-Assisted Development (Claude Code)"
    assert "AI-Assisted Development (Claude Code)" not in profile_for_jd(profile, "Python role.")["skill_categories"]["Tools"]
    assert profile["skills"] == CATS  # input never mutated


def test_cv_shows_skills_by_category(monkeypatch):
    profile = {"personal": {"first_name": "A", "last_name": "B"}, "skills": copy.deepcopy(CATS),
               "projects": [{"name": "P", "stack": ["Python"], "bullets": ["Built it."]}]}
    seen = {}
    monkeypatch.setattr(tailor_mod, "ask_json", lambda system, user, **k: seen.update(user=user) or {
        "summary": "S", "skills": ["ReactJS", "Python", "Git"],
        "projects": [{"name": "P", "stack": ["Python"], "bullets": ["Built it."]}]})
    monkeypatch.setattr(tailor_mod, "ask", lambda *a, **k: "Dear Hiring Team,\n\nHello.")
    monkeypatch.setattr(tailor_mod, "render_pdf", lambda html, path, **k: seen.update(html=html))
    tailor_mod.tailor(profile, "Engineer", "Acme", "Python and React.", job_id=9)
    html = seen["html"]
    assert "<b>Programming Languages:</b> Python" in html
    assert "<b>Web Development:</b> ReactJS" in html and "<b>Tools:</b> Git" in html
    assert html.index("Programming Languages") < html.index("Web Development") < html.index("Tools")
    assert "skill_categories" not in seen["user"]  # the model sees the flat list once, not twice


def test_headline_only_from_profile_and_dates_formatted():
    p = {"personal": {"headlines": ["AI Engineer", "Software Engineer"]}}
    assert tailor_mod.pick_headline(p, "software engineer") == "Software Engineer"
    assert tailor_mod.pick_headline(p, "Senior Staff AI Architect") == "AI Engineer"  # invented: first one instead
    assert tailor_mod.pick_headline({"personal": {}}, "Anything") == ""
    assert [tailor_mod.mmyyyy(x) for x in ("2024-06", "2022-1", "present", "2022", "", "expected 2027-09")] == \
        ["06/2024", "01/2022", "Present", "2022", "", "Expected 09/2027"]


def test_cv_layout_matches_design(monkeypatch):
    profile = {"personal": {"first_name": "A", "last_name": "B", "email": "a@b.c", "phone": "1", "location": "Kerala, India",
                            "headlines": ["Python AI Developer"]},
               "skills": copy.deepcopy(CATS),
               "experience": [{"company": "Digitrell", "title": "Software Engineer", "location": "Kochi, India",
                               "start": "2024-06", "end": "present", "bullets": ["Built R&D tools."]}],
               "education": [{"school": "DSCE", "degree": "B.E.", "location": "Coimbatore, India", "start": "2018-08",
                              "year": "2022", "gpa": "7.77 / 10"}],
               "certifications": ["Python Web Development Expert"],
               "projects": [{"name": "P", "stack": ["Python"], "bullets": ["Built it."]}]}
    seen = {}
    monkeypatch.setattr(tailor_mod, "ask_json", lambda *a, **k: {
        "headline": "Python AI Developer", "summary": "S", "skills": ["Python"],
        "projects": [{"name": "P", "stack": ["Python"], "bullets": ["Built it."]}]})
    monkeypatch.setattr(tailor_mod, "ask", lambda *a, **k: "Dear Hiring Team,\n\nHello.")
    monkeypatch.setattr(tailor_mod, "render_pdf", lambda html, path, **k: seen.update(html=html))
    tailor_mod.tailor(profile, "Engineer", "Acme", "Python.", job_id=9)
    h = seen["html"]
    assert '<div class="headline">Python AI Developer</div>' in h and "<h2>Summary</h2>" in h
    assert '<b>Software Engineer</b><span class="when">06/2024 – Present</span>' in h
    assert '<span>Digitrell</span><span class="place">Kochi</span>' in h
    assert '<b>B.E.</b><span class="when">08/2018 – 2022</span>' in h and "CGPA: 7.77 / 10" in h
    assert "Built R&amp;D tools." in h and "Python Web Development Expert" in h
    assert "<svg" not in h and "a@b.c" in h and "Kerala, India" in h  # plain-text contact line for ATS parsers
    assert h.index("<h2>Summary") < h.index("<h2>Technical Skills") < h.index("<h2>Experience") \
        < h.index("<h2>Projects") < h.index("<h2>Education") < h.index("<h2>Certifications")


def test_promotion_shows_company_once():
    profile = {"personal": {"first_name": "A", "last_name": "B"}, "skills": ["Python"],
               "experience": [
                   {"company": "Digitrell", "title": "AI Engineer", "location": "Kochi", "start": "2025-06",
                    "end": "2026-10", "bullets": ["Moxo."]},
                   {"company": "Digitrell", "title": "Software Engineer", "location": "Kochi", "start": "2024-06",
                    "end": "2025-05", "bullets": ["Web."]},
                   {"company": "Luminar", "title": "Intern", "location": "Kochi", "start": "2022-10",
                    "end": "2023-05", "bullets": ["Django."]}]}
    h = tailor_mod.resume_html(profile, {"summary": "S", "skills": ["Python"], "projects": []})
    assert h.count("<span>Digitrell</span>") == 1 and h.count("<span>Luminar</span>") == 1
    assert "<b>Software Engineer</b>" in h and "06/2024 – 05/2025" in h
