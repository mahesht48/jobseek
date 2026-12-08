"""Public ATS JSON endpoints (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Zoho Recruit): stable, no scraping."""
import html
import json
import re
import threading
import time
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup

from ..config import tls_verify


def _text(raw_html: str) -> str:
    return BeautifulSoup(html.unescape(raw_html or ""), "html.parser").get_text("\n").strip()


def _get(url: str):
    r = httpx.get(url, timeout=30, verify=tls_verify())
    r.raise_for_status()
    return r.json()


def _greenhouse_job(j: dict, token: str) -> dict:
    return {
        "source": "greenhouse",
        "external_job_id": str(j["id"]),
        "company": token,
        "role_title": j["title"],
        "location": (j.get("location") or {}).get("name", ""),
        "jd_raw": _text(j.get("content", "")),
        "apply_url": j["absolute_url"],
        "ats_platform": "greenhouse",
    }


def _lever_job(j: dict, slug: str) -> dict:
    # Lever keeps responsibilities/requirements in `lists`, separate from the intro in descriptionPlain.
    parts = [j.get("descriptionPlain", "")]
    parts += [f"{x.get('text', '')}\n{_text(x.get('content', ''))}" for x in j.get("lists") or []]
    parts.append(j.get("additionalPlain", ""))
    return {
        "source": "lever",
        "external_job_id": j["id"],
        "company": slug,
        "role_title": j["text"],
        "location": (j.get("categories") or {}).get("location", "") or "",
        "jd_raw": "\n\n".join(p.strip() for p in parts if p and p.strip()),
        "apply_url": j.get("applyUrl") or j["hostedUrl"],
        "ats_platform": "lever",
    }


def fetch_greenhouse(token: str) -> list[dict]:
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
    return [_greenhouse_job(j, token) for j in data.get("jobs", [])]


def fetch_lever(slug: str) -> list[dict]:
    return [_lever_job(j, slug) for j in _get(f"https://api.lever.co/v0/postings/{slug}?mode=json")]


def fetch_greenhouse_job(token: str, job_id: str) -> dict:
    return _greenhouse_job(_get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{job_id}"), token)


def fetch_lever_job(slug: str, job_id: str) -> dict:
    return _lever_job(_get(f"https://api.lever.co/v0/postings/{slug}/{job_id}"), slug)


# ---------------------------------------------------------------- Ashby (public posting API)

def _ashby_job(j: dict, board: str) -> dict:
    locs = [j.get("location") or ""] + [x.get("location", "") for x in j.get("secondaryLocations") or []]
    loc = "; ".join(l for l in locs if l)
    if j.get("isRemote") and "remote" not in loc.lower():
        loc = f"Remote, {loc}" if loc else "Remote"
    return {
        "source": "ashby",
        "external_job_id": j["id"],
        "company": board,
        "role_title": j["title"],
        "location": loc,
        "jd_raw": (j.get("descriptionPlain") or _text(j.get("descriptionHtml", ""))).strip(),
        "apply_url": j["jobUrl"],
        "ats_platform": "ashby",
    }


def _ashby_board(board: str) -> list[dict]:
    return [j for j in _get(f"https://api.ashbyhq.com/posting-api/job-board/{board}").get("jobs", [])
            if j.get("isListed", True)]


def fetch_ashby(board: str) -> list[dict]:
    return [_ashby_job(j, board) for j in _ashby_board(board)]


def fetch_ashby_job(board: str, job_id: str) -> dict:
    # The posting API has no single-job endpoint: read the board and pick the job.
    for j in _ashby_board(board):
        if j["id"] == job_id:
            return _ashby_job(j, board)
    raise LookupError(f"Job {job_id} is no longer listed on {board}'s Ashby board")


# ---------------------------------------------------------------- Workable (public widget API)
WORKABLE_API = "https://apply.workable.com/api/v1/widget/accounts"
WORKABLE_GAP_S = 2.0  # between Workable requests: it throttles bursts, especially of unknown names (404s)
_workable_lock = threading.Lock()
_workable_last = 0.0


class WorkableThrottled(RuntimeError):
    """Workable answered 429: wait a few minutes (more requests now only extend it)."""


def _workable_get(url: str):
    global _workable_last
    with _workable_lock:  # one at a time, spaced out, even when the finder runs names in parallel
        wait = _workable_last + WORKABLE_GAP_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            r = httpx.get(url, timeout=30, verify=tls_verify())
        finally:
            _workable_last = time.monotonic()
    if r.status_code == 429:
        raise WorkableThrottled("Workable is throttling requests from this network; try again in a few minutes.")
    r.raise_for_status()
    return r.json()


def _workable_location(j: dict) -> str:
    places = [", ".join(p for p in (x.get("city"), x.get("region"), x.get("country")) if p)
              for x in j.get("locations") or [] if not x.get("hidden")]
    if not any(places):
        places = [", ".join(p for p in (j.get("city"), j.get("state"), j.get("country")) if p)]
    loc = "; ".join(dict.fromkeys(p for p in places if p))
    if j.get("telecommuting") and "remote" not in loc.lower():  # "Remote, Paris, France" stays a Paris remote job
        loc = f"Remote, {loc}" if loc else "Remote"
    return loc


def _workable_job(j: dict, account: str, company: str) -> dict:
    return {
        "source": "workable",
        "external_job_id": j["shortcode"],
        "company": company or account,
        "role_title": j["title"],
        "location": _workable_location(j),
        "jd_raw": _text(j.get("description", "")),
        "apply_url": j.get("url") or f"https://apply.workable.com/{account}/j/{j['shortcode']}/",
        "ats_platform": "workable",
    }


def _workable_board(account: str) -> tuple[str, list[dict]]:
    """(company name, jobs) from the account's public widget feed; one request, descriptions included."""
    data = _workable_get(f"{WORKABLE_API}/{account}?details=true")
    jobs, seen = [], set()
    for j in data.get("jobs", []):
        key = j.get("shortcode") or j.get("url")
        if key and key not in seen:  # the feed can list a job once per location
            seen.add(key)
            jobs.append(j)
    return data.get("name") or account, jobs


def fetch_workable(account: str) -> list[dict]:
    company, jobs = _workable_board(account)
    return [_workable_job(j, account, company) for j in jobs]


def fetch_workable_job(account: str, shortcode: str) -> dict:
    company, jobs = _workable_board(account)
    for j in jobs:
        if j["shortcode"].upper() == shortcode.upper():
            return _workable_job(j, account, company)
    raise LookupError(f"Job {shortcode} is no longer listed on {account}'s Workable page")


# ---------------------------------------------------------------- SmartRecruiters (public posting API)

SR_API = "https://api.smartrecruiters.com/v1/companies"
SR_PAGE = 100
SR_MAX_PAGES = 30  # safety cap per country (Bosch had ~700 India postings in Nov 2026)
SR_COUNTRIES = ("in", "ae")  # India + UAE, matching the cities in profile.json; big MNC boards are global


def _sr_location(loc: dict) -> str:
    full = loc.get("fullLocation") or ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)
    full = ", ".join(p.strip() for p in full.split(",") if p.strip())  # "bengaluru, , India" -> "bengaluru, India"
    return f"Remote, {full}" if loc.get("remote") else full


def _sr_company(p: dict) -> str:
    # Group employers (Delivery Hero) list the brand (talabat, foodpanda...) as a custom field.
    brand = next((f.get("valueLabel") for f in p.get("customField") or [] if f.get("fieldLabel") == "Brands"), "")
    return brand or (p.get("company") or {}).get("name", "")


def _sr_job(d: dict) -> dict:
    sections = (d.get("jobAd") or {}).get("sections") or {}
    parts = [f"{s.get('title', '')}\n{_text(s.get('text', ''))}" for s in sections.values() if s.get("text")]
    return {
        "source": "smartrecruiters",
        "external_job_id": str(d["id"]),
        "company": _sr_company(d),
        "role_title": d["name"],
        "location": _sr_location(d.get("location") or {}),
        "jd_raw": "\n\n".join(p.strip() for p in parts),
        "apply_url": d.get("postingUrl") or d.get("applyUrl") or "",
        "ats_platform": "smartrecruiters",
    }


def fetch_smartrecruiters(company: str, seen, keep) -> tuple[int, list[dict]]:
    """(postings looked at, new matching jobs). Large boards: filter on the list, then open details."""
    listed, jobs = 0, []
    for country in SR_COUNTRIES:
        for page in range(SR_MAX_PAGES):
            content = _get(f"{SR_API}/{company}/postings?country={country}&limit={SR_PAGE}"
                           f"&offset={page * SR_PAGE}").get("content", [])
            listed += len(content)
            for p in content:
                if seen(str(p["id"])) or not keep(p["name"], _sr_location(p.get("location") or {})):
                    continue
                jobs.append(_sr_job(_get(p.get("ref") or f"{SR_API}/{company}/postings/{p['id']}")))
            if len(content) < SR_PAGE:
                break
    return listed, jobs


def fetch_smartrecruiters_job(company: str, job_id: str) -> dict:
    return _sr_job(_get(f"{SR_API}/{company}/postings/{job_id}"))


# ---------------------------------------------------------------- Zoho Recruit (public career site)
# A Zoho Recruit career page (e.g. keyvalue.zohorecruit.in/jobs/Careers) lists every published opening as JSON
# in <input id="jobs">, with a short preview of each description; a job's own page carries the full one in
# `var jobs = JSON.parse('...')`. Zoho's robots.txt allows /jobs/.

ZOHO_DEFAULT_PORTAL = "/jobs/Careers"
ZOHO_DETAIL_DELAY_SECONDS = 1.0
_ZOHO_JOBS_JS = re.compile(r"var\s+jobs\s*=\s*JSON\.parse\('((?:[^'\\]|\\.)*)'\)", re.S)
_JS_ESCAPE = re.compile(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)", re.S)
_JS_SIMPLE = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


def zoho_url(site: str) -> str:
    """companies.json entry ("keyvalue.zohorecruit.in", optionally with its portal path) -> career page URL."""
    site = re.sub(r"^https?://", "", site.strip()).rstrip("/")
    return f"https://{site}" + ("" if "/" in site else ZOHO_DEFAULT_PORTAL)


def _zoho_job(j: dict, url: str, company: str) -> dict:
    loc = ", ".join(x for x in (j.get("City"), j.get("State"), j.get("Country")) if x)
    if j.get("Remote_Job") and "remote" not in loc.lower():
        loc = f"Remote, {loc}" if loc else "Remote"
    return {
        "source": "zohorecruit", "external_job_id": str(j["id"]), "company": company,
        "role_title": (j.get("Posting_Title") or j.get("Job_Opening_Name") or "").strip(),
        "location": loc, "jd_raw": _text(j.get("Job_Description", "")),
        "apply_url": f"{url}/{j['id']}", "ats_platform": "zohorecruit",
    }


def parse_zoho_page(page_html: str, url: str) -> list[dict]:
    """Published openings on a career page; descriptions are only previews (see zoho_description)."""
    soup = BeautifulSoup(page_html, "html.parser")
    box = soup.find("input", id="jobs")
    if not box or not box.get("value"):
        raise LookupError(f"{url} has no Zoho Recruit job list")
    site_name = soup.find("meta", property="og:site_name")
    company = (site_name.get("content") if site_name else "") or urlsplit(url).hostname.split(".")[0]
    jobs = [_zoho_job(j, url, company) for j in json.loads(box["value"]) if j.get("Publish", True) and j.get("id")]
    return [j for j in jobs if j["role_title"]]


def zoho_description(page_html: str) -> str:
    """The full description on a Zoho Recruit job page, or "" if the page isn't one."""
    m = _ZOHO_JOBS_JS.search(page_html)
    if not m:
        return ""
    raw = _JS_ESCAPE.sub(lambda e: chr(int(e.group(1)[1:], 16)) if len(e.group(1)) > 1  # \xNN / \uNNNN
                         else _JS_SIMPLE.get(e.group(1), e.group(1)), m.group(1))  # \n, or \' \- \/ -> the char
    try:
        jobs = json.loads(raw)
    except ValueError:
        return ""
    return _text(jobs[0].get("Job_Description", "")) if jobs and isinstance(jobs[0], dict) else ""


def _zoho_get(url: str) -> str:
    r = httpx.get(url, timeout=30, verify=tls_verify(), follow_redirects=True)
    r.raise_for_status()
    return r.text


def list_zohorecruit(site: str) -> list[dict]:
    url = zoho_url(site)
    return parse_zoho_page(_zoho_get(url), url)


def fetch_zohorecruit(site: str, seen, keep) -> tuple[int, list[dict]]:
    """(openings looked at, new matching jobs with full descriptions): one job page per new match, spaced out."""
    listed = list_zohorecruit(site)
    jobs = []
    for j in listed:
        if seen(j["external_job_id"]) or not keep(j["role_title"], j["location"]):
            continue
        time.sleep(ZOHO_DETAIL_DELAY_SECONDS)
        j["jd_raw"] = zoho_description(_zoho_get(j["apply_url"])) or j["jd_raw"]
        jobs.append(j)
    return len(listed), jobs


_GH_URL = re.compile(r"^https?://(?:job-)?boards(?:\.eu)?\.greenhouse\.io/([\w-]+)/jobs/(\d+)", re.I)
_LEVER_URL = re.compile(r"^https?://jobs\.lever\.co/([\w.-]+)/([0-9a-f-]{36})", re.I)
_ASHBY_URL = re.compile(r"^https?://jobs\.ashbyhq\.com/([\w.%-]+)/([0-9a-f-]{36})", re.I)
_SR_URL = re.compile(r"^https?://(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)/(\d+)", re.I)
_WORKABLE_URL = re.compile(r"^https?://apply\.workable\.com/([\w-]+)/j/([0-9A-Za-z]+)", re.I)


def parse_ats_url(url: str) -> tuple[str, str, str] | None:
    """(platform, board, job id) for a public ATS job link; None for anything else.
    Only these are ever fetched: other sites (LinkedIn, Indeed, Naukri...) are never read."""
    url = (url or "").strip()
    for platform, rx in (("greenhouse", _GH_URL), ("lever", _LEVER_URL), ("ashby", _ASHBY_URL),
                         ("smartrecruiters", _SR_URL), ("workable", _WORKABLE_URL)):
        if m := rx.match(url):
            return platform, m.group(1), m.group(2)
    return None


def fetch_one(platform: str, board: str, job_id: str) -> dict:
    """One job from a link parse_ats_url recognised (looked up by name, so tests can patch each reader)."""
    return globals()[f"fetch_{platform}_job"](board, job_id)


REMOTE_OK_DEFAULT = ["india", "apac", "asia", "worldwide", "anywhere", "global"]


def _has_word(words: list[str], text: str) -> bool:
    """Whole-word/phrase match: "intern" doesn't match "Internal", "lead" doesn't match "Leadership"."""
    return any(re.search(rf"(?<![a-z0-9]){re.escape(w.lower())}(?![a-z0-9])", text) for w in words)


def passes_filter(job: dict, prefs: dict) -> bool:
    title = job["role_title"].lower()
    loc = job["location"].lower().strip()
    if _has_word(prefs.get("exclude_title_words", []), title):
        return False
    if not _has_word(prefs.get("titles", []), title):
        return False
    locs = [l for l in prefs.get("locations", []) if l.lower() != "remote"]
    if not prefs.get("locations") or not loc or _has_word(locs, loc):
        return True
    # "remote" counts only if the job is plain "Remote" or names a region you can work from;
    # "Remote - US" usually needs local work authorisation.
    if "remote" in [l.lower() for l in prefs.get("locations", [])] and _has_word(["remote"], loc):
        rest = re.sub(r"[^a-z]+", " ", loc.replace("remote", "")).strip()
        return not rest or _has_word(prefs.get("remote_ok_regions", REMOTE_OK_DEFAULT), loc)
    return False
