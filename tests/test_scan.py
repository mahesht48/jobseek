"""Check a careers page: robots.txt, refusals, readers. No network: fetch/_get/ask_json are faked."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

import app.api as api
import app.main as main
from app.ingest import scan

IQVIA = "User-Agent: *\nAllow: /_next/static/\nDisallow: /_next/\nDisallow: /*?\n"
EY = "User-agent: *\nDisallow: /services/\nDisallow: /applybutton/\n"
ACCENTURE = "User-agent: *\nDisallow: */careers/jobsearch?\nDisallow: /us-en/careers/admin/\n"


@pytest.mark.parametrize("robots, url, ok", [
    (IQVIA, "https://jobs.iqvia.com/en/jobs?q=python", False),            # "/*?" blocks any query string
    (IQVIA, "https://jobs.iqvia.com/en/jobs/R1581119-0", True),
    (IQVIA, "https://jobs.iqvia.com/_next/static/x.js", True),           # longer Allow wins
    (EY, "https://careers.ey.com/search/?q=python&optionsFacetsDD_country=IN", True),
    (EY, "https://careers.ey.com/services/rss/job/?keywords=python", False),
    (ACCENTURE, "https://www.accenture.com/in-en/careers/jobsearch?jk=python", False),
    (ACCENTURE, "https://www.accenture.com/in-en/careers/jobdetails?id=ATCI-1_en", True),
    ("User-agent: *\nDisallow:\n", "https://x.com/anything", True),     # empty Disallow = allow all
    ("User-agent: job-agent\nDisallow: /\n\nUser-agent: *\nAllow: /\n", "https://x.com/jobs", False),  # our own group
    ("User-agent: *\nDisallow: /*.pdf$\n", "https://x.com/a.pdf", False),
    ("User-agent: *\nDisallow: /*.pdf$\n", "https://x.com/a.pdf?x=1", True),
])
def test_robots_allows(robots, url, ok):
    assert scan.robots_allows(robots, url) is ok


@pytest.mark.parametrize("url, words", [
    ("https://www.linkedin.com/jobs/search/?keywords=python", "LinkedIn is never read"),
    ("https://www.naukrigulf.com/python-jobs", "NaukriGulf is never read"),
    ("https://in.indeed.com/jobs?q=python", "Indeed is never read"),
    ("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite", "Workday career sites block"),
    ("https://boards.greenhouse.io/acme/jobs/123", "That's a single job"),
    ("careers.ey.com", "full link"),
])
def test_refusals(url, words):
    with pytest.raises(scan.ScanError, match=words):
        scan.scan(url)


def _row(i, title, loc):
    return (f'<tr class="data-row"><td><a href="/job/{i}/" class="jobTitle-link">{title}</a></td>'
            f'<td><span class="jobLocation">{loc}</span></td></tr>')


class _Resp:
    def __init__(self, text, url):
        self.text, self.url, self.status_code, self.headers = text, url, 200, {"content-type": "text/html"}


def test_successfactors_pages_and_matches(monkeypatch):
    page1 = "".join(_row(i, "Python Developer" if i == 3 else "Tax Analyst", "Kochi, KL, IN") for i in range(25))
    page2 = _row(99, "Software Engineer", "Bengaluru, KA, IN") + _row(98, "Software Engineer", "Chennai, TN, IN")
    calls = []

    def fake_fetch(url, client=None):
        calls.append(url)
        return _Resp(f"<table>{page2 if 'startrow=25' in url else page1}</table> jobTitle-link", url)

    monkeypatch.setattr(scan, "fetch", fake_fetch)
    monkeypatch.setattr(scan.time, "sleep", lambda s: None)
    monkeypatch.setattr("app.profile.load_profile", lambda: {"preferences": {
        "titles": ["python developer", "software engineer"], "locations": ["kochi", "bengaluru"], "exclude_title_words": []}})
    r = scan.scan("https://careers.ey.com/search/?q=&optionsFacetsDD_country=IN")
    assert r["method"] == "successfactors" and r["site"] == "EY" and r["total"] == 27 and r["matching"] == 2
    assert len(calls) == 2 and "startrow=25" in calls[1] and "optionsFacetsDD_country=IN" in calls[1]
    assert [j["title"] for j in r["jobs"][:2]] == ["Python Developer", "Software Engineer"]  # matches first
    assert r["jobs"][0]["url"] == "https://careers.ey.com/job/3/" and r["jobs"][0]["company"] == "EY"


def test_json_ld_jobs():
    html = '<script type="application/ld+json">' + json.dumps({
        "@type": "JobPosting", "title": "AI Engineer", "url": "https://jobs.x.com/1",
        "hiringOrganization": {"name": "IQVIA"}, "description": "<p>Build RAG systems.</p>",
        "jobLocation": [{"address": {"addressLocality": "Bengaluru", "addressCountry": "India"}}]}) + "</script>"
    (j,) = scan._json_ld_jobs(html, "https://jobs.x.com/1")
    assert j == {"title": "AI Engineer", "location": "Bengaluru, India", "url": "https://jobs.x.com/1",
                 "company": "IQVIA", "description": "Build RAG systems."}


def test_ai_fallback_keeps_only_titles_on_the_page_and_splits_inline_postings(monkeypatch):
    filler = "We are a product engineering company in Kochi. " * 10
    html = (f"<html><body><p>{filler}</p><p>Send your resume to careers@gadgeon.com</p>"
            "<h3>Full stack Developer</h3><p>SmartCity, Kochi</p>"
            "<h3>Senior Full Stack Developer (Angular &amp; Java)</h3><p>Kochi / Bangalore</p>"
            "<h3>Full stack Developer</h3><p>Node and TypeScript, 4+ years.</p>"
            "<h3>Senior Full Stack Developer (Angular &amp; Java)</h3><p>Java and Angular.</p></body></html>")
    monkeypatch.setattr(scan, "ask_json", lambda *a, **k: {"jobs": [
        {"title": "Full stack Developer", "location": "SmartCity, Kochi", "link": ""},
        {"title": "Senior Full Stack Developer (Angular & Java)", "location": "Kochi / Bangalore", "link": ""},
        {"title": "Quantum Astronaut", "location": "Kochi", "link": ""}]})  # not on the page: dropped
    jobs = scan._ai_jobs(html, "https://www.gadgeon.com/join-us/")
    assert [j["title"] for j in jobs] == ["Full stack Developer", "Senior Full Stack Developer (Angular & Java)"]
    tail = "\n\nContact email for applications: careers@gadgeon.com"  # the page's one address, added last
    assert jobs[0]["description"] == "Full stack Developer\nNode and TypeScript, 4+ years." + tail  # not the Senior's text
    assert jobs[1]["description"] == "Senior Full Stack Developer (Angular & Java)\nJava and Angular." + tail


def test_javascript_only_page_is_reported(monkeypatch):
    with pytest.raises(scan.ScanError, match="JavaScript"):
        scan._ai_jobs("<html><body><div id=root></div></body></html>", "https://x.com/careers")


def test_blocked_by_status_is_reported(monkeypatch):
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(403, text="denied")
    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(scan.ScanError, match="blocks automated requests"):
        scan.fetch("https://www.tcs.example/careers", client)


def test_scan_add_reads_the_job_page_then_adds(monkeypatch):
    monkeypatch.setattr(scan, "job_text", lambda url: "Python AI Developer. Build RAG pipelines with FastAPI. " * 5)
    c = TestClient(main.app)
    body = {"url": "https://careers.ey.com/job/1/", "title": "DE-Python-AI Developer", "company": "EY",
            "location": "Bengaluru, KA, IN", "description": ""}
    r = c.post("/api/scan/add", json=body).json()
    assert r["existing"] is False and r["job"]["role"] == "DE-Python-AI Developer" and r["job"]["company"] == "EY"
    assert r["job"]["stage"] == "new" and r["job"]["posting_url"] == "https://careers.ey.com/job/1/"
    assert c.post("/api/scan/add", json=body).json()["existing"] is True  # same link again: not duplicated


def test_scan_endpoint_turns_refusals_into_422():
    r = TestClient(main.app).post("/api/scan", json={"url": "https://www.linkedin.com/jobs/view/1"})
    assert r.status_code == 422 and "never read" in r.json()["detail"]
