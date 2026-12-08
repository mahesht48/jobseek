"""Kerala IT-park job pages (public HTML, no login; robots.txt allows it or publishes no rules).

Read politely: listing pages first, then a detail page only for jobs that are new, not past their
closing date, and whose title passes the profile filter, one request per second.
"""
import codecs
import re
import time
from datetime import date, datetime
from typing import Callable

import httpx
from bs4 import BeautifulSoup

from ..config import tls_verify
from .amazon import fetch_amazon  # registered in FETCHERS below, enabled via companies.json "pages"

USER_AGENT = "job-agent/0.1 (personal job search; reads new listings once a day)"
DETAIL_DELAY_SECONDS = 1.0
INFOPARK_MAX_PAGES = 40  # safety cap; the site had 25 pages (~500 open listings) in Nov 2026

Seen = Callable[[str], bool]  # external_job_id -> already in the database?
Keep = Callable[[str, str], bool]  # (title, location) -> passes the profile filter?


def _cp1252_fallback(err: UnicodeDecodeError):
    # These sites mix Windows-1252 bytes (bullets, dashes, quotes) into pages declared as UTF-8.
    return err.object[err.start:err.end].decode("cp1252", errors="replace"), err.end


codecs.register_error("cp1252_fallback", _cp1252_fallback)


def _today() -> date:
    return date.today()


def _get(url: str) -> str:
    r = httpx.get(url, timeout=30, verify=tls_verify(), follow_redirects=True, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    return r.content.decode("utf-8", errors="cp1252_fallback")


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def _date(text: str, *formats: str) -> date | None:
    text = re.sub(r"\s+", " ", (text or "").strip())
    for f in formats:
        try:
            return datetime.strptime(text, f).date()
        except ValueError:
            continue
    return None


def _text(el) -> str:
    lines = (ln.strip() for ln in el.get_text("\n").splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# ---------------------------------------------------------------- Infopark (Kochi, Thrissur, Cherthala)

INFOPARK_LIST = "https://infopark.in/companies-job"
INFOPARK_LOCATION = "Infopark, Kochi, Kerala"
_INFOPARK_DETAIL = re.compile(r"/company-jobs/details/\d+/(\d+)")


def parse_infopark_list(html: str) -> list[dict]:
    rows = []
    for tr in _soup(html).select("table.table tbody tr"):
        cells = tr.find_all("td")
        link = tr.find("a", href=_INFOPARK_DETAIL)
        if len(cells) < 5 or not link:
            continue
        rows.append({
            "external_job_id": _INFOPARK_DETAIL.search(link["href"]).group(1),
            "posted": _date(cells[0].get_text(), "%d-%m-%Y"),
            "role_title": cells[1].get_text(" ", strip=True),
            "company": cells[2].get_text(" ", strip=True),
            "apply_by": _date(cells[3].get_text(), "%d %b %Y", "%d %B %Y"),
            "apply_url": link["href"],
        })
    return rows


def parse_infopark_detail(html: str) -> str:
    box = _soup(html).select_one("div.deatil-box")
    if not box:
        return ""
    if box.h4:
        box.h4.decompose()  # the title, already known
    return _text(box)  # includes the contact block with the apply email


def fetch_infopark(seen: Seen, keep: Keep, today: date | None = None) -> tuple[int, list[dict]]:
    """(listings looked at, new matching jobs with full descriptions). Reads every page of open listings."""
    today = today or _today()
    listed, jobs, ids = 0, [], set()
    for page in range(1, INFOPARK_MAX_PAGES + 1):
        rows = [r for r in parse_infopark_list(_get(INFOPARK_LIST + (f"?page={page}" if page > 1 else "")))
                if r["external_job_id"] not in ids]
        if not rows:
            break  # past the last page (or the site repeats its last page)
        ids.update(r["external_job_id"] for r in rows)
        listed += len(rows)
        for row in rows:
            if (row["apply_by"] and row["apply_by"] < today) or seen(row["external_job_id"]) \
                    or not keep(row["role_title"], INFOPARK_LOCATION):
                continue
            time.sleep(DETAIL_DELAY_SECONDS)
            jobs.append(_job("infopark", row, INFOPARK_LOCATION, parse_infopark_detail(_get(row["apply_url"]))))
        time.sleep(DETAIL_DELAY_SECONDS)
    return listed, jobs


# ---------------------------------------------------------------- UL CyberPark (Kozhikode)

UL_LIST = "https://www.ulcyberpark.com/jobs"
UL_LOCATION = "UL CyberPark, Kozhikode, Kerala"
_UL_DETAIL = re.compile(r"job_vacancy\?job_id=(\d+)")


def parse_ul_list(html: str) -> list[dict]:
    rows = []
    for tr in _soup(html).select("div.table-job table.table tr"):
        cells = tr.find_all("td")
        link = tr.find("a", href=_UL_DETAIL)
        if len(cells) < 3 or not link:
            continue
        title = cells[0].find("a")
        closing = re.search(r"(\d{2}-\d{2}-\d{4})", cells[0].get_text(" "))
        rows.append({
            "external_job_id": _UL_DETAIL.search(link["href"]).group(1),
            "posted": None,
            "role_title": (title or cells[0]).get_text(" ", strip=True),
            "company": cells[1].get_text(" ", strip=True),
            "apply_by": _date(closing.group(1), "%d-%m-%Y") if closing else None,
            "apply_url": link["href"],
        })
    return rows


def parse_ul_detail(html: str) -> str:
    soup = _soup(html)
    box = soup.select_one("div.job_border")
    if not box:
        return ""
    listed_email = next((a["href"][7:] for a in box.select("a[href^='mailto:']")), "")
    for el in box.select("h2.main_title_head, h4.sub_title, h4.email_title"):
        el.decompose()  # title, closing date and the "Email :" label: kept elsewhere
    for a in box.select("a[href^='mailto:']"):
        a.decompose()
    text = _text(box)
    # The listed email goes last, so an address the description asks for (e.g. "share the resume
    # to ...") is picked as the recipient first.
    return f"{text}\n\nContact email for applications: {listed_email}" if listed_email else text


def fetch_ulcyberpark(seen: Seen, keep: Keep, today: date | None = None) -> tuple[int, list[dict]]:
    today = today or _today()
    rows = parse_ul_list(_get(UL_LIST))
    jobs = []
    for row in rows:
        if (row["apply_by"] and row["apply_by"] < today) or seen(row["external_job_id"]) \
                or not keep(row["role_title"], UL_LOCATION):
            continue
        time.sleep(DETAIL_DELAY_SECONDS)
        jobs.append(_job("ulcyberpark", row, UL_LOCATION, parse_ul_detail(_get(row["apply_url"]))))
    return len(rows), jobs


def _job(source: str, row: dict, location: str, description: str) -> dict:
    return {
        "source": source, "external_job_id": row["external_job_id"], "company": row["company"],
        "role_title": row["role_title"], "location": location, "jd_raw": description,
        "apply_url": row["apply_url"], "ats_platform": source, "apply_by": row["apply_by"],
    }


FETCHERS = {"infopark": fetch_infopark, "ulcyberpark": fetch_ulcyberpark, "amazon": fetch_amazon}
