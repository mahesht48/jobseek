"""Hard requirements decided by code: years of experience from the profile's dates, mandatory languages,
and a dealbreaker always lands below the cut-off. The model is faked."""
from datetime import date

import pytest

from app.config import settings
from app.scoring import scorer

PROFILE = {"skills": ["Python", "TypeScript", "SQL"], "experience": [
    {"title": "AI Engineer", "start": "2026-10", "end": "present"},
    {"title": "Software Engineer", "start": "2024-06", "end": "2026-10"},
    {"title": "Python Full Stack Developer Intern", "start": "2022-10", "end": "2023-05"},
]}
TODAY = date(2026, 12, 12)


def test_professional_years_skip_internships_and_count_overlaps_once():
    assert scorer.professional_years(PROFILE, TODAY) == 2.5
    gap = {"experience": [{"title": "Dev", "start": "2020-01", "end": "2021-01"},
                          {"title": "Dev", "start": "2020-06", "end": "2020-09"},   # inside the first job
                          {"title": "Dev", "start": "2022-01", "end": "2022-07"}]}  # after a gap
    assert scorer.professional_years(gap, TODAY) == 1.5
    support = {"experience": PROFILE["experience"] + [
        {"title": "Support Engineer", "start": "2023-08", "end": "2024-03", "counts_as_development": False}]}
    assert scorer.professional_years(support, TODAY) == 2.5  # a support job isn't development experience


@pytest.mark.parametrize("out, expected", [
    ({"required_years": 3}, ["Requires 3+ years of experience; you have 2.5 (internships not counted)"]),
    ({"required_years": 2}, []),
    ({"required_years": "2.5"}, []),
    ({"required_years": None}, []),
    ({"required_years": "lots"}, []),                     # unreadable: left to the model's own judgement
    ({"missing_required_languages": ["Go", "python"]}, ["Requires Go, which isn't in your profile"]),
])
def test_hard_requirement_misses(out, expected):
    assert scorer.hard_requirement_misses(PROFILE, out, TODAY) == expected


def _score(monkeypatch, model_out):
    monkeypatch.setattr(scorer, "profile_for_jd", lambda p, jd, loc="": p)
    monkeypatch.setattr(scorer, "ask_json", lambda *a, **k: dict(model_out))
    monkeypatch.setattr(scorer, "professional_years", lambda p, today=None: 2.5)
    return scorer.score_job(PROFILE, "AI Engineer", "JD")


def test_fewer_years_than_required_drops_below_the_cutoff(monkeypatch):
    monkeypatch.setattr(settings, "min_score", 60)
    out = _score(monkeypatch, {"score": 85, "dealbreakers": [], "required_years": 3})
    assert out["score"] == 59 and out["dealbreakers"] == ["Requires 3+ years of experience; you have 2.5 (internships not counted)"]


def test_model_dealbreakers_also_land_below_the_cutoff(monkeypatch):
    monkeypatch.setattr(settings, "min_score", 70)
    out = _score(monkeypatch, {"score": 90, "dealbreakers": ["UAE nationals only"], "required_years": 1})
    assert out["score"] == 69 and out["dealbreakers"] == ["UAE nationals only"]


def test_a_real_match_keeps_its_score(monkeypatch):
    out = _score(monkeypatch, {"score": 90, "dealbreakers": [], "required_years": 2, "missing_required_languages": []})
    assert out["score"] == 90 and out["dealbreakers"] == []
