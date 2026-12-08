"""Jobs the user adds by hand: a pasted description and/or a link.

Greenhouse/Lever links are read through their public APIs. Every other link (LinkedIn, Indeed,
Naukri, company sites) is NEVER fetched: it is only stored so the user can open it to apply,
and the user pastes the description.
"""
import hashlib
import re
from urllib.parse import urlparse

from ..config import settings
from ..llm import ask_json
from . import boards

MIN_DESCRIPTION = 150  # characters; less than this is not enough to score or tailor against

EXTRACT_SYSTEM = """Extract the job's details from this posting text. Use only what the text states.
Return JSON: {"title": str, "company": str, "location": str}. Use "" for anything not stated."""

_SITES = {"linkedin.com": "linkedin", "indeed.": "indeed", "naukri.com": "naukri", "glassdoor.": "glassdoor",
          "instahyre.com": "instahyre", "wellfound.com": "wellfound", "infopark.in": "infopark",
          "ulcyberpark.com": "ulcyberpark", "technopark.org": "technopark", "bayt.com": "bayt",
          "gulftalent.com": "gulftalent", "naukrigulf.com": "naukrigulf", "dubizzle.com": "dubizzle"}


_LABELS = {"linkedin": "LinkedIn", "indeed": "Indeed", "naukri": "Naukri", "glassdoor": "Glassdoor",
           "instahyre": "Instahyre", "wellfound": "Wellfound", "infopark": "Infopark",
           "ulcyberpark": "UL CyberPark", "technopark": "Technopark", "bayt": "Bayt", "gulftalent": "GulfTalent",
           "naukrigulf": "NaukriGulf", "dubizzle": "Dubizzle"}


class AddJobError(ValueError):
    pass


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def site_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return next((name for key, name in _SITES.items() if key in host), "other") if host else "pasted"


def extract_meta(description: str) -> dict:
    out = ask_json(EXTRACT_SYSTEM, description[:6000], max_tokens=300, model=settings.scoring_model or None)
    return {k: str(out.get(k) or "").strip() for k in ("title", "company", "location")}


def build_job(url: str = "", description: str = "", title: str = "", company: str = "", location: str = "") -> dict:
    """The Job fields for a hand-added job. Raises AddJobError with a message for the user."""
    url, description = url.strip(), description.strip()
    if url and not re.match(r"^https?://", url):
        raise AddJobError("The link should start with http:// or https://")

    ats = boards.parse_ats_url(url)
    if ats and not description:
        kind, board, job_id = ats
        try:
            job = boards.fetch_one(kind, board, job_id)
        except Exception as e:
            raise AddJobError(f"Couldn't read that {kind} job ({e}). Paste the description instead.")
        job["company"] = company.strip() or job["company"]
        return job

    if len(description) < MIN_DESCRIPTION:
        if url:
            site = _LABELS.get(site_of(url))
            what = f"{site} pages aren't" if site else "Links from that site aren't"
            raise AddJobError(f"{what} read automatically. Paste the job description too.")
        raise AddJobError("Paste the full job description (title, responsibilities and requirements).")

    title, company, location = title.strip(), company.strip(), location.strip()
    if not (title and company):
        meta = extract_meta(description)
        title, company = title or meta["title"], company or meta["company"]
        location = location or meta["location"]
        if not (title and company):
            raise AddJobError("Couldn't find the job title and company in the text. Fill them in.")

    if ats:  # an ATS link plus a pasted description: keep its real identity so it dedupes with ingested jobs
        kind, board, job_id = ats
        source, external_id, platform = kind, job_id, kind
    else:
        key = url.lower().rstrip("/") or normalize(description)
        source, external_id, platform = "manual", hashlib.sha256(key.encode()).hexdigest()[:32], site_of(url)
    return {
        "source": source, "external_job_id": external_id, "company": company, "role_title": title,
        "location": location, "jd_raw": description, "apply_url": url, "ats_platform": platform,
    }
