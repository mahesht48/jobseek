import copy

import pytest

from app.profile import profile_for_jd
from app.scoring import scorer
from app.tailor import tailor as tailor_mod

COND = "AI-Assisted Development (Claude Code)"
PROFILE = {
    "skills": ["Python", "NestJS"],
    "conditional_skills": [{"skill": COND, "only_if_jd_mentions": ["claude code", "github copilot"]}],
    "projects": [{"name": "Platform", "stack": ["NestJS"], "bullets": ["Built it."]}],
}
JD_WITH = "You will ship features fast using Claude Code and modern tooling."
JD_WITHOUT = "Python backend role. Experience with code reviews and coding standards."


def test_skill_added_only_when_jd_mentions_it():
    original = copy.deepcopy(PROFILE)
    assert COND in profile_for_jd(PROFILE, JD_WITH)["skills"]
    assert profile_for_jd(PROFILE, JD_WITHOUT)["skills"] == ["Python", "NestJS"]
    assert "conditional_skills" not in profile_for_jd(PROFILE, JD_WITH)
    assert PROFILE == original  # cached profile is never mutated


def test_matching_is_case_insensitive_and_needs_the_phrase():
    assert COND in profile_for_jd(PROFILE, "Familiarity with GITHUB COPILOT a plus")["skills"]
    assert COND not in profile_for_jd(PROFILE, "We use GitHub and a copilot mindset")["skills"]


@pytest.mark.parametrize("jd, expected", [(JD_WITH, True), (JD_WITHOUT, False)])
def test_scorer_sees_skill_only_for_matching_jd(monkeypatch, jd, expected):
    prompts = []
    monkeypatch.setattr(scorer, "ask_json", lambda system, user, **k: prompts.append(user) or {"score": 70})
    scorer.score_job(PROFILE, "Engineer", jd)
    assert (COND in prompts[0]) is expected
    assert "conditional_skills" not in prompts[0] and "only_if_jd_mentions" not in prompts[0]


def test_tailor_rejects_conditional_skill_when_jd_does_not_call_for_it(monkeypatch):
    out = {"summary": "s", "skills": ["Python", COND],
           "projects": [{"name": "Platform", "stack": ["NestJS"], "bullets": ["Built it."]}]}
    monkeypatch.setattr(tailor_mod, "ask_json", lambda *a, **k: out)
    with pytest.raises(ValueError, match="invented skill: AI-Assisted Development"):
        tailor_mod.tailor(PROFILE, "Engineer", "Acme", JD_WITHOUT, job_id=1)
    assert tailor_mod.guard(profile_for_jd(PROFILE, JD_WITH), out) == []  # allowed when the JD asks for it
