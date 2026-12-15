import pytest

from app.tailor.tailor import guard


@pytest.fixture
def profile():
    return {
        "skills": ["Python", "FastAPI", "PostgreSQL"],
        "projects": [
            {
                "name": "Job Agent",
                "stack": ["Python", "FastAPI"],
                "bullets": ["Cut manual applications by 40% across 120 postings."],
            }
        ],
    }


def tailored(**overrides):
    out = {
        "summary": "Backend engineer.",
        "skills": ["python", "FastAPI"],
        "projects": [
            {
                "name": "Job Agent",
                "stack": ["FastAPI"],
                "bullets": ["Reduced manual applications by 40% over 120 postings."],
            }
        ],
    }
    out.update(overrides)
    return out


def test_clean_pass(profile):
    assert guard(profile, tailored()) == []


def test_invented_skill(profile):
    errs = guard(profile, tailored(skills=["Python", "Kubernetes"]))
    assert errs == ["invented skill: Kubernetes"]


def test_unknown_project(profile):
    proj = {"name": "Secret Startup", "stack": ["Python"], "bullets": ["Built it."]}
    errs = guard(profile, tailored(projects=[proj]))
    assert errs == ["unknown project: Secret Startup"]


def test_new_number_in_bullet(profile):
    proj = {"name": "Job Agent", "stack": ["Python"], "bullets": ["Cut manual applications by 75%."]}
    errs = guard(profile, tailored(projects=[proj]))
    assert len(errs) == 1 and errs[0].startswith("new number in 'Job Agent'")


# ---------------------------------------------------------------- application email fact check

from app.tailor.tailor import cover_problems  # noqa: E402

COVER_PROFILE = {"summary": "AI Engineer with 2+ years of experience.", "experience": [
    {"company": "Digitrell", "start": "2024-06", "end": "2026-10", "bullets": ["Cut API latency by 40%."]}]}


@pytest.mark.parametrize("text, ok", [
    ("I have over 2 years of experience building RAG systems.", True),
    ("With two years of Python experience, I cut API latency by 40%.", True),
    ("I have over three years of web development experience.", False),   # spelled out
    ("I bring 5+ years of backend work.", False),
    ("I improved throughput by 70%.", False),                             # invented metric
    ("I would love to join Litmus7 as an AI Engineer.", True),           # digit from the company name
    ("No numbers at all, just one clear reason to talk.", True),          # 'one' without a unit is fine
])
def test_cover_problems(text, ok):
    assert (cover_problems(COVER_PROFILE, text, "AI Engineer", "Litmus7") == []) is ok


def test_tailor_retries_the_email_then_refuses_it(monkeypatch):
    from app.tailor import tailor as tailor_mod
    profile = tailor_mod.profile_for_jd(__import__("app.profile", fromlist=["load_profile"]).load_profile(), "", "")
    project = profile["projects"][0]
    monkeypatch.setattr(tailor_mod, "ask_json", lambda *a, **k: {
        "summary": "s", "skills": [], "projects": [{"name": project["name"], "stack": [], "bullets": []}]})
    monkeypatch.setattr(tailor_mod, "render_resume", lambda *a, **k: "cv.pdf")
    drafts = iter(["Dear team, I have 9 years of experience.", "Dear team, I'd like to apply."])
    prompts = []
    monkeypatch.setattr(tailor_mod, "ask", lambda system, user, **k: prompts.append(user) or next(drafts))
    out = tailor_mod.tailor(profile, "AI Engineer", "Acme", "JD", job_id=1)
    assert out["cover_letter"] == "Dear team, I'd like to apply." and "9 years" in prompts[1]
    monkeypatch.setattr(tailor_mod, "ask", lambda *a, **k: "Dear team, I have 9 years of experience.")
    with pytest.raises(ValueError, match="fact check"):
        tailor_mod.tailor(profile, "AI Engineer", "Acme", "JD", job_id=1)


def test_cv_shape_retry_then_fix(monkeypatch):
    """Wrong shape (summary too long and without the highlight, 3 projects, 5 bullets each): the model is asked
    again; still wrong, the 2 most relevant projects are kept with 4 bullets each."""
    import copy
    from app.tailor import tailor as tailor_mod
    profile = {"personal": {}, "skills": ["Python"], "highlights": ["Moxo Bot"],
               "projects": [{"name": n, "stack": ["Python"], "bullets": ["Built it."] * 4} for n in ("A", "B", "C")]}
    long = {"summary": "s" * 1000, "skills": ["Python"],
            "projects": [{"name": n, "stack": ["Python"], "bullets": ["Built it."] * 5} for n in ("C", "A", "B")]}
    assert len(tailor_mod.length_problems(long)) == 5  # summary, 3 projects, bullets x3
    assert "the summary must mention Moxo Bot" in tailor_mod.length_problems(long, 2, ["Moxo Bot"])
    prompts, seen = [], {}
    monkeypatch.setattr(tailor_mod, "ask_json", lambda system, user, **k: prompts.append(user) or copy.deepcopy(long))
    monkeypatch.setattr(tailor_mod, "render_resume", lambda p, out, job_id: seen.update(out=out) or "cv.pdf")
    tailor_mod.tailor(profile, "Engineer", "Acme", "Python.", job_id=1, cover_letter="Dear team, hello.")
    assert len(prompts) == 3 and "exactly 2" in prompts[1] and "mention Moxo Bot" in prompts[1]
    assert [p["name"] for p in seen["out"]["projects"]] == ["C", "A"]
    assert all(len(p["bullets"]) == 4 for p in seen["out"]["projects"])


def test_always_two_projects_topped_up_from_the_profile():
    from app.tailor import tailor as tailor_mod
    profile = {"projects": [{"name": n, "stack": ["Python"], "bullets": ["Built it."] * 6} for n in ("A", "B", "C")]}
    picked = tailor_mod.pick_projects(profile, [{"name": "B", "stack": [], "bullets": ["Rephrased."]}])
    assert [p["name"] for p in picked] == ["B", "A"] and picked[0]["bullets"] == ["Rephrased."]
    assert picked[1]["bullets"] == ["Built it."] * 4  # the profile's own words, cut to 4 bullets
    assert tailor_mod.length_problems({"summary": "", "projects": picked[:1]}) == ["1 projects; exactly 2"]
