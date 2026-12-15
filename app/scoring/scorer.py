import json
import re
from datetime import date

from ..config import settings
from ..llm import ask_json
from ..profile import for_prompt, profile_for_jd

SYSTEM = """You are a blunt recruiter-side screener. Score how well a candidate fits a job.
Use ONLY facts in the candidate profile. Do not assume skills that are not listed.
Return JSON: {"score": 0-100, "missing_skills": [str], "dealbreakers": [str], "rationale": str,
"required_years": number or null, "missing_required_languages": [str]}.
Dealbreakers = hard requirements the candidate clearly fails (years of experience, location/visa, mandatory stack).
Score above 80 only if there are no dealbreakers and the core stack matches.
`required_years`: the minimum years of experience THIS role asks for (the lower end of a range: "3-5 years" -> 3;
"2+ years" -> 2), or null if it states none. Ignore other roles listed in the same posting and anything marked
preferred or nice to have.
`missing_required_languages`: programming languages the JD makes mandatory that the profile does not list. Leave
out alternatives the candidate already covers ("Python, Go or Java" with Python listed -> none missing) and
languages that are only a plus.
If the profile has a `relocation` note, the candidate will move to the job's city: the location itself is not
a dealbreaker (an explicit requirement such as local nationality or existing residency still is)."""

_INTERNSHIP = re.compile(r"\b(intern|internship|trainee|apprentice)\b", re.I)


def _month(value: str, today: date) -> int:
    """'2024-06' -> months since year 0; 'present' -> this month."""
    if not value or str(value).lower() == "present":
        return today.year * 12 + today.month - 1
    y, m = (int(x) for x in str(value).split("-")[:2])
    return y * 12 + m - 1


def professional_years(profile: dict, today: date | None = None) -> float:
    """Years of paid development work from the profile's experience dates: internships and roles marked
    `"counts_as_development": false` (e.g. a support job) left out, overlapping jobs counted once (an end month
    that is the next job's start month isn't counted twice)."""
    today = today or date.today()
    spans = sorted((_month(e.get("start"), today), _month(e.get("end", "present"), today))
                   for e in profile.get("experience", []) if e.get("start") and not _INTERNSHIP.search(e.get("title", ""))
                   and e.get("counts_as_development", True) is not False)
    months, cur_start, cur_end = 0, None, None
    for start, end in spans:
        if cur_end is None or start > cur_end:
            if cur_end is not None:
                months += cur_end - cur_start
            cur_start, cur_end = start, end
        else:
            cur_end = max(cur_end, end)
    if cur_end is not None:
        months += cur_end - cur_start
    return round(months / 12, 1)


def hard_requirement_misses(profile: dict, out: dict, today: date | None = None) -> list[str]:
    """Dealbreakers decided by code from what the model read in the JD: fewer years than the role's minimum,
    or a mandatory programming language the profile doesn't have."""
    misses = []
    try:
        required = float(out.get("required_years")) if out.get("required_years") is not None else None
    except (TypeError, ValueError):
        required = None
    have = professional_years(profile, today)
    if required and required > have:
        misses.append(f"Requires {required:g}+ years of experience; you have {have:g} (internships not counted)")
    known = {s.lower() for s in profile.get("skills", []) if isinstance(s, str)}
    for lang in out.get("missing_required_languages") or []:
        if isinstance(lang, str) and lang.strip() and lang.strip().lower() not in known:
            misses.append(f"Requires {lang.strip()}, which isn't in your profile")
    return misses


def score_job(profile: dict, job_title: str, jd: str, location: str = "") -> dict:
    profile = profile_for_jd(profile, jd, location)
    job = f"{job_title} ({location})" if location else job_title
    user = f"PROFILE:\n{json.dumps(for_prompt(profile), indent=1)}\n\nJOB: {job}\n\nJD:\n{jd[:12000]}"
    out = ask_json(SYSTEM, user, max_tokens=800, model=settings.scoring_model or None)
    out["score"] = int(out.get("score", 0))
    out["dealbreakers"] = list(dict.fromkeys(list(out.get("dealbreakers") or []) + hard_requirement_misses(profile, out)))
    if out["dealbreakers"]:
        # Below the cut-off, so a job that fails a hard requirement lands in "Not a fit", never in "To apply".
        out["score"] = min(out["score"], settings.min_score - 1)
    return out
