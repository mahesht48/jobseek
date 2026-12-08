import json

from ..config import settings
from ..llm import ask_json
from ..profile import for_prompt, profile_for_jd

SYSTEM = """You are a blunt recruiter-side screener. Score how well a candidate fits a job.
Use ONLY facts in the candidate profile. Do not assume skills that are not listed.
Return JSON: {"score": 0-100, "missing_skills": [str], "dealbreakers": [str], "rationale": str}.
Dealbreakers = hard requirements the candidate clearly fails (years of experience, location/visa, mandatory stack).
Score above 80 only if there are no dealbreakers and the core stack matches.
If the profile has a `relocation` note, the candidate will move to the job's city: the location itself is not
a dealbreaker (an explicit requirement such as local nationality or existing residency still is)."""


def score_job(profile: dict, job_title: str, jd: str, location: str = "") -> dict:
    profile = profile_for_jd(profile, jd, location)
    job = f"{job_title} ({location})" if location else job_title
    user = f"PROFILE:\n{json.dumps(for_prompt(profile), indent=1)}\n\nJOB: {job}\n\nJD:\n{jd[:12000]}"
    out = ask_json(SYSTEM, user, max_tokens=800, model=settings.scoring_model or None)
    out["score"] = int(out.get("score", 0))
    if out.get("dealbreakers"):
        out["score"] = min(out["score"], 60)
    return out
