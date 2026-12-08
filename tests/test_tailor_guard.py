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
