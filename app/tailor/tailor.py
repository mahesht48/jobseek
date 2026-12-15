import json
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from ..config import settings
from ..llm import ask, ask_json
from ..pdf import render_pdf
from ..profile import for_prompt, group_skills, profile_for_jd

# Every CV shows exactly PROJECTS projects (fewer only if the profile has fewer) and runs to at most MAX_PAGES
# A4 pages: limits for the parts the model writes (experience comes from the profile as is).
PROJECTS, MAX_BULLETS, MAX_SUMMARY, MAX_PAGES = 2, 4, 900, 2

SYSTEM = f"""You tailor a resume to a job. You may ONLY: pick exactly {PROJECTS} projects, most relevant
first, reorder skills/bullets, and rephrase existing bullets to mirror JD terminology. NEVER add a skill, tool, employer, or number that is not
in the profile. Keep every metric exactly as given.
Return JSON: {{"headline": str, "summary": str, "skills": [str], "projects": [{{"name": str, "stack": [str], "bullets": [str]}}]}}.
The CV is read by ATS software first: use the JD's own keywords wherever the profile truly supports them.
`summary`: 4-5 sentences, at most {MAX_SUMMARY} characters, rich in those keywords; it must name every item in the
profile's `highlights` (its live products). Every phrase in `summary` must be backed by the profile: never claim a
skill, practice or trait it doesn't show (e.g. algorithms/data structures, remote work, low latency, stakeholder
management) just because the JD asks for it. At most {MAX_BULLETS} bullets per project, `stack` at most 10 items.
`headline` is copied exactly from `personal.headlines`: the one closest to the job title.
`skills` must be a subset of profile skills, most relevant first; include every skill that is relevant to the job
(usually 20-35): the CV groups them by category. Project names must match the profile exactly."""

def length_problems(out: dict, want: int = PROJECTS, highlights: list[str] = ()) -> list[str]:
    """Breaks of the CV's shape: wrong number of projects, a summary that leaves out a highlight (a live product
    the profile wants on every CV), or parts long enough to push it past MAX_PAGES."""
    errs = [f"the summary must mention {h}" for h in highlights if h.lower() not in out.get("summary", "").lower()]
    if len(out.get("summary", "")) > MAX_SUMMARY:
        errs.append(f"summary is {len(out['summary'])} characters; at most {MAX_SUMMARY}")
    if len(out.get("projects", [])) != want:
        errs.append(f"{len(out.get('projects', []))} projects; exactly {want}")
    errs += [f"'{p.get('name')}' has {len(p.get('bullets', []))} bullets; at most {MAX_BULLETS}"
             for p in out.get("projects", []) if len(p.get("bullets", [])) > MAX_BULLETS]
    return errs


def pick_projects(profile: dict, projects: list[dict]) -> list[dict]:
    """Exactly PROJECTS projects: the model's picks first (most relevant), topped up from the profile if it chose
    too few, each cut to MAX_BULLETS bullets. Topped-up ones are the profile's own words, so nothing is invented."""
    chosen = [p for p in projects if p.get("name")][:PROJECTS]
    names = {p["name"] for p in chosen}
    chosen += [{"name": p["name"], "stack": p.get("stack", [])[:10], "bullets": p.get("bullets", [])}
               for p in profile.get("projects", []) if p["name"] not in names][:PROJECTS - len(chosen)]
    return [{**p, "bullets": p.get("bullets", [])[:MAX_BULLETS]} for p in chosen]


_NUM = re.compile(r"\d[\d,.]*%?")


def _nums(s: str) -> set[str]:
    return set(_NUM.findall(s))


def pick_headline(profile: dict, wanted: str | None) -> str:
    """The title shown beside the name: only one of `personal.headlines` (first one if the model strays)."""
    options = profile.get("personal", {}).get("headlines") or []
    match = next((h for h in options if h.lower() == (wanted or "").strip().lower()), None)
    return match or (options[0] if options else "")


def mmyyyy(value) -> str:
    """CV dates: "2024-06" -> "06/2024", "present" -> "Present", "expected 2027-09" -> "Expected 09/2027",
    "2022" stays."""
    s = str(value or "").strip()
    if m := re.fullmatch(r"(?i)expected\s+(.+)", s):
        return f"Expected {mmyyyy(m.group(1))}"
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})", s):
        return f"{int(m.group(2)):02d}/{m.group(1)}"
    return s.capitalize() if s.lower() == "present" else s


def guard(profile: dict, out: dict) -> list[str]:
    """Return a list of violations; empty means the output only rephrases real content."""
    errs = []
    allowed_skills = {s.lower() for s in profile["skills"]}
    for s in out.get("skills", []):
        if s.lower() not in allowed_skills:
            errs.append(f"invented skill: {s}")
    projects = {p["name"]: p for p in profile["projects"]}
    for p in out.get("projects", []):
        src = projects.get(p["name"])
        if not src:
            errs.append(f"unknown project: {p['name']}")
            continue
        src_nums = _nums(" ".join(src["bullets"]))
        src_stack = {s.lower() for s in src["stack"]}
        for b in p["bullets"]:
            if _nums(b) - src_nums:
                errs.append(f"new number in '{p['name']}': {b[:60]}")
        for s in p.get("stack", []):
            if s.lower() not in src_stack:
                errs.append(f"invented stack item in '{p['name']}': {s}")
    return errs


_WORD_NUMS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve "
                                         "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
_NUM_TOKEN = r"\d+(?:\.\d+)?|" + "|".join(_WORD_NUMS)
# "3 years", "three years", "2+ years", "over two years", "5 yrs": a claim about time, in digits or words.
_YEARS = re.compile(rf"\b({_NUM_TOKEN})\s*\+?\s*(?:years?|yrs?)\b", re.I)
_DIGITS = re.compile(r"\d+(?:\.\d+)?")


def _as_number(token: str) -> str:
    token = token.lower()
    return str(_WORD_NUMS[token]) if token in _WORD_NUMS else token.lstrip("0") or "0"


def cover_problems(profile: dict, text: str, job_title: str = "", company: str = "") -> list[str]:
    """Facts in an application email that the profile doesn't support; empty means it only uses real ones.
    Every number must appear in the profile (or in the job title / company name, e.g. "Litmus7"), and a
    "N years" claim must match a "N years" figure the profile itself states (e.g. "2+ years")."""
    source = json.dumps(profile, ensure_ascii=False)
    known = {_as_number(n) for n in _DIGITS.findall(source + " " + job_title + " " + company)}
    profile_years = {_as_number(m.group(1)) for m in _YEARS.finditer(source)}
    errs = []
    for m in _YEARS.finditer(text or ""):
        if _as_number(m.group(1)) not in profile_years:
            errs.append(f"'{m.group(0)}': the profile states {', '.join(sorted(profile_years)) or 'no'} year(s)")
    for n in _DIGITS.findall(text or ""):
        if _as_number(n) not in known:
            errs.append(f"number {n} is not in the profile")
    return list(dict.fromkeys(errs))


def _resume_dir() -> Path:
    d = Path(settings.output_dir) / "resumes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resume_html(profile: dict, out: dict) -> str:
    env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"), autoescape=True)
    env.filters["mmyyyy"] = mmyyyy
    env.filters["url"] = lambda u: u if "://" in u else f"https://{u}"
    env.filters["short_url"] = lambda u: u.split("://")[-1].rstrip("/").removeprefix("www.")
    # Project links come from the profile, never from the model's output.
    project_links = {pr["name"]: pr["link"] for pr in profile.get("projects", []) if pr.get("link")}
    # Skills grouped by the profile's categories ("Programming Languages — Python, ..."), most relevant first.
    return env.get_template("resume.html").render(p=profile, t=out, skill_groups=group_skills(profile, out["skills"]),
                                                  project_links=project_links)


def render_resume(profile: dict, out: dict, job_id: int) -> str:
    """Draw the CV PDF from the tailored content. The content is saved beside it (job_<id>.json) so a later
    profile change (link, education, ...) can redraw the CV without asking the model again."""
    out = {**out, "headline": pick_headline(profile, out.get("headline")),
           # Content saved under older limits is brought to today's (2 projects, up to 4 bullets each) on a redraw.
           "projects": pick_projects(profile, out.get("projects", []))}
    html = resume_html(profile, out)
    d = _resume_dir()
    (d / f"job_{job_id}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    pdf = d / f"job_{job_id}.pdf"
    render_pdf(html, str(pdf), max_pages=MAX_PAGES)  # headless Chromium print-to-PDF: real, selectable text
    return str(pdf)


def saved_content(job_id: int) -> dict | None:
    f = _resume_dir() / f"job_{job_id}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def tailor(profile: dict, job_title: str, company: str, jd: str, job_id: int, location: str = "",
           cover_letter: str | None = None) -> dict:
    """Tailored CV + application email. Pass `cover_letter` to keep an existing email and redo only the CV."""
    # Conditional skills only when this JD calls for them; a relocation note only for jobs in those places.
    profile = profile_for_jd(profile, jd, location)
    user = f"PROFILE:\n{json.dumps(for_prompt(profile), indent=1)}\n\nJOB: {job_title} at {company}\n\nJD:\n{jd[:12000]}"
    out, errs = None, []
    want = min(PROJECTS, len(profile.get("projects", [])))
    highlights = profile.get("highlights", [])
    for _ in range(3):  # retry with feedback if the guard trips
        prompt = user + (f"\n\nYour last attempt violated these rules, fix them: {errs}" if errs else "")
        out = ask_json(SYSTEM, prompt, max_tokens=2500)
        errs = guard(profile, out)
        shape = length_problems(out, want, highlights)
        if not errs and not shape:
            break
        errs = errs + shape
    errs = guard(profile, out)
    if errs:
        raise ValueError(f"Tailoring failed the fabrication guard: {errs}")
    # Still the wrong shape after the retries: keep the 2 most relevant (topped up from the profile), 4 bullets each.
    out["projects"] = pick_projects(profile, out.get("projects", []))

    cover = cover_letter
    if cover is None:
        cover_prompt = f"PROFILE:\n{json.dumps(for_prompt(profile))}\n\nJOB: {job_title} at {company}\n\nJD:\n{jd[:6000]}"
        problems = []
        for _ in range(3):  # retry with feedback if the email states something the profile doesn't
            cover = ask(
                "Write the body of a job application email, about 120 words. Start with a greeting line such as "
                "'Dear Hiring Team,'. Do not add a sign-off, name or contact details; they are added separately. "
                "Plain, specific, no clichés, no claims beyond the profile. Never state a number or a length of "
                "experience the profile doesn't state exactly. "
                "If the profile has a `relocation` note, state it in one sentence.",
                cover_prompt + (f"\n\nYour last draft stated things the profile doesn't, fix them: {problems}"
                                if problems else ""),
                max_tokens=500,
            ).strip()
            problems = cover_problems(profile, cover, job_title, company)
            if not problems:
                break
        if problems:
            raise ValueError(f"The application email failed the fact check: {problems}")
        if profile.get("relocation") and "relocat" not in cover.lower():
            cover += f"\n\nI am {profile['relocation'][0].lower()}{profile['relocation'][1:]}"

    return {"resume_path": render_resume(profile, out, job_id), "cover_letter": cover.strip()}
