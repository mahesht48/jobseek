"""Amazon jobs (amazon.jobs): the public JSON behind its job search; robots.txt doesn't disallow it.

The list response already carries the full description and qualifications, so no detail pages are opened.
Read politely: one page of 100 per second, India and UAE only.
"""
import time
from datetime import date
from typing import Callable

import httpx

from ..config import tls_verify
from .boards import _text

USER_AGENT = "job-agent/0.1 (personal job search; reads new listings once a day)"
PAGE_DELAY_SECONDS = 1.0
SEARCH = "https://www.amazon.jobs/en/search.json"
SITE = "https://www.amazon.jobs"
COUNTRIES = ("IND", "ARE")  # India + UAE, matching the cities in profile.json
PAGE = 100
MAX_PAGES = 30  # safety cap per country (India had ~2,000 jobs in Nov 2026)


def _get(params: dict) -> dict:
    r = httpx.get(SEARCH, params=params, timeout=30, verify=tls_verify(), headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    return r.json()


def _flag(v) -> bool:
    return v is True or str(v).lower() == "true"


def _job(j: dict) -> dict:
    parts = [_text(j.get("description", ""))]
    for label, key in (("Basic qualifications", "basic_qualifications"),
                       ("Preferred qualifications", "preferred_qualifications")):
        if j.get(key):
            parts.append(f"{label}\n{_text(j[key])}")
    return {
        "source": "amazon",
        "external_job_id": str(j["id_icims"]),
        # company_name is the legal entity ("ADCI - Karnataka", "AWS India - Karnataka"): show the brand
        "company": "AWS" if (j.get("company_name") or "").startswith("AWS") else "Amazon",
        "role_title": j["title"],
        "location": j.get("normalized_location") or j.get("location") or "",
        "jd_raw": "\n\n".join(p.strip() for p in parts if p.strip()),
        "apply_url": SITE + j["job_path"],
        "ats_platform": "amazon",
    }


def fetch_amazon(seen: Callable[[str], bool], keep: Callable[[str, str], bool],
                 today: date | None = None) -> tuple[int, list[dict]]:
    """(listings looked at, new matching jobs). Campus-hiring and intern roles are skipped."""
    listed, jobs = 0, []
    for country in COUNTRIES:
        for page in range(MAX_PAGES):
            batch = _get({"country": country, "result_limit": PAGE, "offset": page * PAGE,
                          "sort": "recent"}).get("jobs", [])
            listed += len(batch)
            for j in batch:
                if _flag(j.get("university_job")) or _flag(j.get("is_intern")):
                    continue
                job = _job(j)
                if not seen(job["external_job_id"]) and keep(job["role_title"], job["location"]):
                    jobs.append(job)
            if len(batch) < PAGE:
                break
            time.sleep(PAGE_DELAY_SECONDS)
    return listed, jobs
