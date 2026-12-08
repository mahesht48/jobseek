"""Check a careers page the user pastes: list its openings and mark the ones matching the profile.

Same rules as every other source: LinkedIn/Naukri/Indeed are never read, robots.txt is honoured
(including `*` and `$` patterns), and sites that block automated requests are reported, not worked around.
Pages are read in this order of preference:
  1. a public job-board API (Greenhouse, Lever, Ashby, SmartRecruiters board links),
  2. SAP SuccessFactors career sites (e.g. careers.ey.com): their search-result table, a few pages,
  3. JobPosting structured data embedded in the page (schema.org JSON-LD),
  4. otherwise the model lists the openings from the page text; only titles that really appear on the page are kept.
"""
import hashlib
import json
import re
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

from ..config import settings, tls_verify
from ..llm import ask_json
from . import boards

USER_AGENT = "Mozilla/5.0 (compatible; job-agent/0.1; personal job search)"
PAGE_DELAY_SECONDS = 1.0
SF_MAX_PAGES = 10  # SuccessFactors: 25 results per page
MAX_JOBS = 300
AI_TEXT_LIMIT = 80_000  # characters of page text for the AI fallback (pages may inline every full posting)

NEVER_READ = {"linkedin.com": "LinkedIn", "naukrigulf.com": "NaukriGulf", "naukri.com": "Naukri", "indeed.": "Indeed",
              "glassdoor.": "Glassdoor"}
BOT_WALLED = {"myworkdayjobs.com": "Workday career sites", "tcs.com": "TCS", "ibegin.tcs.com": "TCS iBegin"}


class ScanError(ValueError):
    """A message for the user: why this page can't be read automatically."""


# ---------------------------------------------------------------- robots.txt

def _robots_rules(text: str, agent: str = "job-agent") -> list[tuple[bool, str]]:
    """(allow, pattern) rules that apply to us: the group naming our agent, else the `*` group."""
    groups, current, seen_rule = {}, [], False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (x.strip() for x in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if seen_rule:  # a new group starts
                current, seen_rule = [], False
            current.append(value.lower())
            for a in current:
                groups.setdefault(a, [])
        elif key in ("allow", "disallow") and current:
            seen_rule = True
            if value:  # an empty Disallow means "allow everything"
                for a in current:
                    groups[a].append((key == "allow", value))
    for name, rules in groups.items():
        if name != "*" and name in agent.lower():
            return rules
    return groups.get("*", [])


def _pattern_matches(pattern: str, path: str) -> bool:
    rx = "".join(".*" if ch == "*" else re.escape(ch) for ch in pattern.rstrip("$"))
    return re.match(rx + ("$" if pattern.endswith("$") else ""), path) is not None


def robots_allows(robots_txt: str, url: str) -> bool:
    """Longest matching rule wins; on a tie, Allow wins (Google's rules)."""
    parts = urlsplit(url)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    best = None
    for allow, pattern in _robots_rules(robots_txt):
        if _pattern_matches(pattern, path):
            if best is None or len(pattern) > len(best[1]) or (len(pattern) == len(best[1]) and allow):
                best = (allow, pattern)
    return best is None or best[0]


# ---------------------------------------------------------------- fetching

def _client() -> httpx.Client:
    return httpx.Client(timeout=30, verify=tls_verify(), follow_redirects=True, headers={"User-Agent": USER_AGENT})


def _site(url: str) -> str:
    host = urlsplit(url).hostname or ""
    parts = [p for p in host.split(".") if p not in ("www", "careers", "jobs", "job", "apply", "join")]
    name = parts[-2] if len(parts) >= 2 else (parts[0] if parts else host)
    return name.upper() if len(name) <= 3 else name.capitalize()


def check_allowed(url: str) -> None:
    host = (urlsplit(url).hostname or "").lower()
    for key, name in NEVER_READ.items():
        if key in host:
            raise ScanError(f"{name} is never read automatically. Open the job there and paste it with Add job.")
    for key, name in BOT_WALLED.items():
        if host.endswith(key):
            raise ScanError(f"{name} block automated requests, so this page can't be checked. "
                            "Open a job there and paste it with Add job.")


def fetch(url: str, client: httpx.Client | None = None) -> httpx.Response:
    """GET a page if the site's robots.txt allows it. ScanError (with a reason) otherwise."""
    check_allowed(url)
    c = client or _client()
    parts = urlsplit(url)
    try:
        r = c.get(f"{parts.scheme}://{parts.netloc}/robots.txt")
        robots = r.text if r.status_code == 200 and "html" not in r.headers.get("content-type", "") else ""
        if r.status_code >= 500:
            raise ScanError(f"{parts.netloc} isn't answering properly right now. Try again later.")
    except httpx.HTTPError as e:
        raise ScanError(f"Couldn't reach {parts.netloc} ({type(e).__name__}).")
    if robots and not robots_allows(robots, url):
        raise ScanError(f"{parts.netloc}'s robots.txt asks automated tools not to read this page. "
                        "Open a job there and paste it with Add job.")
    try:
        r = c.get(url)
    except httpx.HTTPError as e:
        raise ScanError(f"Couldn't load the page ({type(e).__name__}).")
    if r.status_code in (401, 403, 429):
        raise ScanError(f"{parts.netloc} blocks automated requests (HTTP {r.status_code}). "
                        "Open a job there and paste it with Add job.")
    if r.status_code >= 400:
        raise ScanError(f"The page answered HTTP {r.status_code}. Check the link.")
    return r


# ---------------------------------------------------------------- readers

_BOARD_URLS = [
    ("greenhouse", re.compile(r"^https?://(?:job-)?boards(?:\.eu)?\.greenhouse\.io/([\w-]+)/?(?:[?#].*)?$", re.I)),
    ("lever", re.compile(r"^https?://jobs\.lever\.co/([\w.-]+)/?(?:[?#].*)?$", re.I)),
    ("ashby", re.compile(r"^https?://jobs\.ashbyhq\.com/([\w.%-]+)/?(?:[?#].*)?$", re.I)),
    ("smartrecruiters", re.compile(r"^https?://(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)/?(?:[?#].*)?$", re.I)),
    ("workable", re.compile(r"^https?://apply\.workable\.com/([\w-]+)/?(?:[?#].*)?$", re.I)),
    ("zohorecruit", re.compile(r"^https?://([\w-]+\.zohorecruit\.(?:com|in|eu|com\.au|jp)(?:/jobs/[\w-]+)?)/?(?:[?#].*)?$",
                               re.I)),
]


def _from_board(platform: str, board: str) -> list[dict]:
    if platform == "smartrecruiters":
        out = []
        for country in boards.SR_COUNTRIES:
            for page in range(boards.SR_MAX_PAGES):
                content = boards._get(f"{boards.SR_API}/{board}/postings?country={country}&limit={boards.SR_PAGE}"
                                      f"&offset={page * boards.SR_PAGE}").get("content", [])
                out += [{"title": p["name"], "location": boards._sr_location(p.get("location") or {}),
                         "url": f"https://jobs.smartrecruiters.com/{board}/{p['id']}", "company": boards._sr_company(p)}
                        for p in content]
                if len(content) < boards.SR_PAGE:
                    break
        return out
    fetcher = {"greenhouse": boards.fetch_greenhouse, "lever": boards.fetch_lever, "ashby": boards.fetch_ashby,
               "workable": boards.fetch_workable, "zohorecruit": boards.list_zohorecruit}[platform]
    return [{"title": j["role_title"], "location": j["location"], "url": j["apply_url"],
             "company": j["company"] if platform in ("workable", "zohorecruit") else board}
            for j in fetcher(board)]


def _successfactors(url: str, first: httpx.Response, client: httpx.Client) -> list[dict]:
    """SAP SuccessFactors career sites: rows of tr.data-row with a.jobTitle-link; 25 per page via `startrow`."""
    def rows(html: str) -> list[dict]:
        out = []
        for tr in BeautifulSoup(html, "html.parser").select("tr.data-row"):
            a, loc = tr.select_one("a.jobTitle-link"), tr.select_one("span.jobLocation")
            if a and a.get("href"):
                out.append({"title": a.get_text(" ", strip=True), "location": loc.get_text(" ", strip=True) if loc else "",
                            "url": urljoin(url, a["href"])})
        return out

    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    jobs, page_rows, page = [], rows(first.text), 1
    while True:
        jobs += page_rows
        if len(page_rows) < 25 or len(jobs) >= MAX_JOBS or page >= SF_MAX_PAGES:
            return jobs
        time.sleep(PAGE_DELAY_SECONDS)
        query["startrow"] = str(page * 25)
        page_rows = rows(fetch(urlunsplit(parts._replace(query=urlencode(query))), client).text)
        page += 1


def _json_ld_jobs(html: str, url: str) -> list[dict]:
    out = []
    for sc in BeautifulSoup(html, "html.parser").select('script[type="application/ld+json"]'):
        try:
            data = json.loads(sc.string or "")
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for d in items:
            if not isinstance(d, dict) or d.get("@type") != "JobPosting":
                continue
            locs = d.get("jobLocation") or []
            locs = locs if isinstance(locs, list) else [locs]
            where = "; ".join(", ".join(x for x in (((l or {}).get("address") or {}).get("addressLocality"),
                                                    ((l or {}).get("address") or {}).get("addressCountry")) if isinstance(x, str) and x)
                              for l in locs)
            org = d.get("hiringOrganization") or {}
            out.append({"title": d.get("title", ""), "location": where, "url": d.get("url") or url,
                        "company": org.get("name", "") if isinstance(org, dict) else "",
                        "description": BeautifulSoup(d.get("description", ""), "html.parser").get_text("\n").strip()})
    return [j for j in out if j["title"]]


def page_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for el in soup.select("script, style, noscript, svg, nav, header, footer, form"):
        el.decompose()
    lines = (ln.strip() for ln in soup.get_text("\n").splitlines())
    return "\n".join(ln for ln in lines if ln)


AI_SYSTEM = """You read the text of a company careers page and list the job openings on it.
Return JSON: {"jobs": [{"title": str, "location": str, "link": str}]}.
Copy each title exactly as written on the page. `link` is the job's own URL from LINKS if there is one, else "".
Only real openings: not menu items, departments, blog posts or "send us your CV" notes. If there are none, return {"jobs": []}."""


def _ai_jobs(html: str, url: str) -> list[dict]:
    text = page_text(html)
    if len(text) < 300:
        raise ScanError("This page loads its jobs with JavaScript, so it can't be read here. "
                        "Open a single job and paste it with Add job.")
    soup = BeautifulSoup(html, "html.parser")
    links = {a.get_text(" ", strip=True): urljoin(url, a["href"]) for a in soup.select("a[href]")
             if 3 <= len(a.get_text(strip=True)) <= 120}
    out = ask_json(AI_SYSTEM, f"PAGE URL: {url}\n\nLINKS:\n" + "\n".join(f"{t} -> {h}" for t, h in list(links.items())[:400])
                   + f"\n\nPAGE TEXT:\n{text[:AI_TEXT_LIMIT]}", max_tokens=3000, model=settings.scoring_model or None)
    jobs, lower = [], text.lower()
    titles = [j for j in out.get("jobs", []) if isinstance(j, dict) and j.get("title")]
    for j in titles:
        title = j["title"].strip()
        if title.lower() not in lower:  # the model may not invent openings
            continue
        link = (j.get("link") or "").strip()
        link = link if link.startswith("http") and link in links.values() else url
        jobs.append({"title": title, "location": (j.get("location") or "").strip(), "url": link})
    # Listings shown inline on one page (no link per job): the description is the text from the title's last
    # appearance as a line of its own (the full posting usually follows a summary list) up to the next title.
    lines = [ln.lower() for ln in text.splitlines()]
    starts = {j["title"].lower(): [i for i, ln in enumerate(lines) if ln == j["title"].lower()] for j in jobs}
    for j in jobs:
        own = starts[j["title"].lower()]
        if j["url"] != url or not own:
            continue
        begin = own[-1]
        later = [i for t, idx in starts.items() if t != j["title"].lower() for i in idx if i > begin]
        end = min(later or [begin + 120])
        j["description"] = "\n".join(text.splitlines()[begin:end])[:8000]
    # Inline listings often name one address for every job ("send your resume to careers@..."): pass it on,
    # last, so an address inside the posting itself is still picked first (as for UL CyberPark).
    emails = sorted(set(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text)))
    if len(emails) == 1:
        for j in jobs:
            if j.get("description") and emails[0] not in j["description"]:
                j["description"] += f"\n\nContact email for applications: {emails[0]}"
    return jobs


def scan(url: str) -> dict:
    """{"site", "method", "jobs": [{title, location, url, company, description?, matches}], "total", "matching"}."""
    url = (url or "").strip()
    if not re.match(r"^https?://", url):
        raise ScanError("Paste the full link, starting with https://")
    check_allowed(url)
    if "amazon.jobs" in url:
        raise ScanError("Amazon jobs are already checked by Find new jobs (India and UAE).")
    if boards.parse_ats_url(url):
        raise ScanError("That's a single job. Use Add job for it; paste the company's job board link here instead.")

    site, method = _site(url), ""
    for platform, rx in _BOARD_URLS:
        if m := rx.match(url):
            try:
                jobs, method, site = _from_board(platform, m.group(1)), platform, m.group(1)
            except (httpx.HTTPError, LookupError):
                raise ScanError(f"Couldn't read the {platform} board '{m.group(1)}'. Check the link.")
            break
    else:
        client = _client()
        r = fetch(url, client)
        if "jobTitle-link" in r.text:
            jobs, method = _successfactors(str(r.url), r, client), "successfactors"
        elif ld := _json_ld_jobs(r.text, str(r.url)):
            jobs, method = ld, "structured data"
        else:
            jobs, method = _ai_jobs(r.text, str(r.url)), "page text (AI)"

    from ..profile import load_profile  # late: tests point the profile path at the example file
    prefs = load_profile()["preferences"]
    seen, out = set(), []
    for j in jobs[:MAX_JOBS]:
        key = (j["title"].lower(), j["url"])
        if key in seen:
            continue
        seen.add(key)
        j.setdefault("company", "")
        j["company"] = j["company"] or site
        j["matches"] = boards.passes_filter({"role_title": j["title"], "location": j["location"]}, prefs)
        out.append(j)
    out.sort(key=lambda j: not j["matches"])
    return {"site": site, "method": method, "jobs": out, "total": len(out),
            "matching": sum(j["matches"] for j in out)}


def job_text(url: str) -> str:
    """The description on a single job page (for adding a scanned job): structured data, a known
    description block, or the page's main text."""
    r = fetch(url)
    if zoho := boards.zoho_description(r.text):  # Zoho Recruit job pages build their text with a script
        return zoho
    if ld := _json_ld_jobs(r.text, url):
        if ld[0].get("description"):
            return ld[0]["description"]
    soup = BeautifulSoup(r.text, "html.parser")
    for sel in ("span.jobdescription", "div.jobDisplay", "[class*=job-description]", "[class*=jobDescription]",
                "main", "article"):
        if el := soup.select_one(sel):
            text = page_text(str(el))
            if len(text) > 200:
                return text[:20000]
    return page_text(r.text)[:20000]


# ---------------------------------------------------------------- watched careers pages (Find new jobs)

def careers_id(page_url: str, job: dict) -> str:
    """Stable ID for a job on a watched page: its own link, or page + title for openings listed inline."""
    key = job["url"] if job["url"] != page_url else f"{page_url}#{job['title'].lower()}"
    return key if len(key) <= 128 else hashlib.sha1(key.encode()).hexdigest()


def fetch_careers(entry: str | dict, seen) -> tuple[int, list[dict]]:
    """(openings listed, new matching jobs with descriptions) for a companies.json "careers" entry:
    a careers page URL, or {"url": ..., "company": ...} to name the company. Detail pages are opened
    one per second, only for new jobs that pass your title/location filter."""
    url, company = (entry, "") if isinstance(entry, str) else (entry["url"], entry.get("company", ""))
    result = scan(url)
    jobs = []
    for j in result["jobs"]:
        ext = careers_id(url, j)
        if not j["matches"] or seen(ext):
            continue
        description = j.get("description") or ""
        if not description and j["url"] != url:
            time.sleep(PAGE_DELAY_SECONDS)
            try:
                description = job_text(j["url"])
            except ScanError:
                pass  # keep the job; the posting link is still there
        jobs.append({"source": "careers", "external_job_id": ext, "company": company or j["company"],
                     "role_title": j["title"], "location": j["location"], "jd_raw": description,
                     "apply_url": j["url"], "ats_platform": "careers"})
    return result["total"], jobs
