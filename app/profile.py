import copy
import json
import os
from functools import lru_cache

from .config import settings


def load_profile() -> dict:
    """The profile, re-read whenever profile.json changes, so edits apply without restarting the server."""
    path = settings.profile_path
    return _load(path, os.stat(path).st_mtime_ns)


@lru_cache(maxsize=4)
def _load(path: str, mtime_ns: int) -> dict:
    with open(path, encoding="utf-8") as f:
        return normalize_skills(json.load(f))


def normalize_skills(p: dict) -> dict:
    """`skills` may be written as categories ({"Programming Languages": ["Python", ...], ...}).
    Keep them as `skill_categories` (for the CV) and make `skills` the flat list everything else uses."""
    if isinstance(p.get("skills"), dict):
        p["skill_categories"] = p["skills"]
        p["skills"] = [s for group in p["skill_categories"].values() for s in group]
    return p


def for_prompt(p: dict) -> dict:
    """The profile as sent to a model: `skills` already lists every skill, so drop the CV-only grouping."""
    return {k: v for k, v in p.items() if k not in ("skill_categories", "featured_skills", "featured_projects")}


def group_skills(profile: dict, chosen: list[str]) -> list[tuple[str, list[str]]]:
    """[(category, skills)] for the CV: categories in profile order, skills in `chosen` (relevance) order,
    empty categories left out. Without categories in the profile: one untitled group."""
    cats = profile.get("skill_categories")
    if not cats:
        return [("", list(chosen))] if chosen else []
    where = {s.lower(): cat for cat, items in cats.items() for s in items}
    groups: dict[str, list[str]] = {cat: [] for cat in cats}
    other = []
    for s in chosen:
        (groups[where[s.lower()]] if s.lower() in where else other).append(s)
    out = [(cat, items) for cat, items in groups.items() if items]
    return out + ([("Other", other)] if other else [])


def profile_for_jd(profile: dict, jd: str, location: str = "") -> dict:
    """The profile as one job should see it.

    Each entry in `conditional_skills` is added to `skills` only when the JD mentions one of its
    `only_if_jd_mentions` keywords. The `conditional_skills` block itself is never passed on, so a
    model can't use a skill the JD didn't call for (and the tailoring guard rejects it if it tries).

    Likewise `preferences.relocation_notes`: a note becomes `relocation` only when the job's location
    (not its description: an Indian job may mention Dubai clients) names one of its places.
    """
    p = normalize_skills(copy.deepcopy(profile))  # load_profile() is cached: never mutate it
    jd_lower = (jd or "").lower()
    skills = p.setdefault("skills", [])
    for c in p.pop("conditional_skills", []):
        if c["skill"] not in skills and any(k.lower() in jd_lower for k in c.get("only_if_jd_mentions", [])):
            skills.append(c["skill"])
            if "skill_categories" in p:  # shown under its own category on the CV ("Other" if none given)
                p["skill_categories"].setdefault(c.get("category", "Other"), []).append(c["skill"])
    loc = (location or "").lower()
    for r in p.get("preferences", {}).pop("relocation_notes", []):
        if loc and any(k.lower() in loc for k in r.get("only_if_location_mentions", [])):
            p["relocation"] = r["note"]
            break
    return p
