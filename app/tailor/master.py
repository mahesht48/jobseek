"""Your general CV (not tailored to a job): every skill by category, every project, all education.
Built straight from profile.json, no AI call, so it is exactly what the profile says.

    python -m app.tailor.master            -> output/resumes/<First>_<Last>_Resume.pdf
"""
import re
from pathlib import Path

from ..config import settings
from ..pdf import render_pdf
from ..profile import load_profile
from .tailor import resume_html

HEADLINE = "Full-Stack AI Engineer"  # used when it's in personal.headlines; else the first headline


def master_resume(profile: dict | None = None) -> str:
    p = load_profile() if profile is None else profile
    headlines = p.get("personal", {}).get("headlines") or [""]
    out = {"headline": HEADLINE if HEADLINE in headlines else headlines[0],
           "summary": p.get("summary", ""),
           "skills": list(p["skills"]),  # conditional skills stay out: they're only for JDs that ask
           "projects": p.get("projects", [])}
    name = re.sub(r"[^A-Za-z0-9]+", "_", f"{p['personal'].get('first_name', '')} {p['personal'].get('last_name', '')}")
    d = Path(settings.output_dir) / "resumes"
    d.mkdir(parents=True, exist_ok=True)
    pdf = d / f"{name.strip('_')}_Resume.pdf"
    render_pdf(resume_html(p, out), str(pdf))
    return str(pdf)


if __name__ == "__main__":
    print(Path(master_resume()).resolve())
