"""Zoho Recruit career pages and watched company careers pages (companies.json "careers"). No network."""
import html
import json

from fastapi.testclient import TestClient

from app.ingest import boards, scan

ZOHO_JOBS = [
    {"id": "111", "Posting_Title": "AI Engineer", "City": "Kochi", "Country": "India", "Remote_Job": False,
     "Publish": True, "Job_Description": "<p>Ship <b>LLM</b> features.</p>"},
    {"id": "222", "Posting_Title": "Backend Engineer", "City": "", "Country": "India", "Remote_Job": True,
     "Publish": True, "Job_Description": "Python."},
    {"id": "333", "Posting_Title": "Lead Software Engineer", "City": "Kochi", "Country": "India", "Publish": True},
    {"id": "444", "Posting_Title": "Hidden Role", "City": "Kochi", "Publish": False},
]
ZOHO_PAGE = ('<html><head><meta property="og:site_name" content="KeyValue Software Systems"></head><body>'
             f'<input type="hidden" id="jobs" value="{html.escape(json.dumps(ZOHO_JOBS))}"></body></html>')
# A job page as Zoho serves it: the job JSON inside a JS string, with \xNN, \- and \/ escapes.
ZOHO_JOB_PAGE = (r"<html><script>var jobs = JSON.parse('[{\x22id\x22:\x22111\x22,\x22Posting_Title\x22:"
                 r"\x22AI Engineer\x22,\x22Job_Description\x22:\x22\x3Cp\x3EShip \\\x22LLM\\\x22 features "
                 r"in Kochi \- it\x27s fun.\x3C\\\/p\x3E\x3Cli\x3EPython\x3C\\\/li\x3E\x22}]');"
                 "\nvar page_id = '1';</script></html>")
PREFS = {"titles": ["ai engineer", "backend engineer", "software engineer"], "locations": ["remote", "kochi"],
         "exclude_title_words": ["lead"], "remote_ok_regions": ["india"]}


def test_zoho_page_is_mapped_with_links():
    url = boards.zoho_url("keyvalue.zohorecruit.in")
    assert url == "https://keyvalue.zohorecruit.in/jobs/Careers"
    assert boards.zoho_url("https://acme.zohorecruit.com/jobs/Tech/") == "https://acme.zohorecruit.com/jobs/Tech"
    jobs = boards.parse_zoho_page(ZOHO_PAGE, url)
    assert [j["external_job_id"] for j in jobs] == ["111", "222", "333"]  # unpublished one left out
    assert jobs[0] == {"source": "zohorecruit", "external_job_id": "111", "company": "KeyValue Software Systems",
                       "role_title": "AI Engineer", "location": "Kochi, India", "jd_raw": "Ship \nLLM\n features.",
                       "apply_url": "https://keyvalue.zohorecruit.in/jobs/Careers/111", "ats_platform": "zohorecruit"}
    assert jobs[1]["location"] == "Remote, India"
    assert [boards.passes_filter(j, PREFS) for j in jobs] == [True, True, False]


def test_zoho_page_without_job_list_is_an_error():
    try:
        boards.parse_zoho_page("<html></html>", "https://x.zohorecruit.in/jobs/Careers")
        raise AssertionError("expected LookupError")
    except LookupError as e:
        assert "no Zoho Recruit job list" in str(e)


def test_zoho_job_page_gives_the_full_description():
    assert boards.zoho_description(ZOHO_JOB_PAGE) == 'Ship "LLM" features in Kochi - it\'s fun.\nPython'
    assert boards.zoho_description("<html>no jobs here</html>") == ""


def test_fetch_zohorecruit_opens_only_new_matching_jobs(monkeypatch):
    opened = []
    monkeypatch.setattr(boards, "_zoho_get", lambda url: opened.append(url) or (
        ZOHO_PAGE if url.endswith("/Careers") else ZOHO_JOB_PAGE))
    monkeypatch.setattr(boards.time, "sleep", lambda s: None)
    keep = lambda t, l: boards.passes_filter({"role_title": t, "location": l}, PREFS)  # noqa: E731
    listed, jobs = boards.fetch_zohorecruit("keyvalue.zohorecruit.in", seen=lambda i: i == "222", keep=keep)
    assert listed == 3 and [j["external_job_id"] for j in jobs] == ["111"]
    assert opened == ["https://keyvalue.zohorecruit.in/jobs/Careers", "https://keyvalue.zohorecruit.in/jobs/Careers/111"]
    assert jobs[0]["jd_raw"].startswith('Ship "LLM" features')


def test_check_a_careers_page_reads_zoho_boards(monkeypatch):
    asked = []
    monkeypatch.setattr(boards, "list_zohorecruit",
                        lambda site: asked.append(site) or boards.parse_zoho_page(ZOHO_PAGE, boards.zoho_url(site)))
    monkeypatch.setattr("app.profile.load_profile", lambda: {"preferences": PREFS})
    out = scan.scan("https://keyvalue.zohorecruit.in/jobs/Careers")
    assert asked == ["keyvalue.zohorecruit.in/jobs/Careers"] and out["method"] == "zohorecruit"
    assert out["total"] == 3 and out["matching"] == 2
    assert out["jobs"][0]["company"] == "KeyValue Software Systems"
    # Adding one reads the full description from the job's script-built page.
    monkeypatch.setattr(scan, "fetch", lambda url, client=None: type("R", (), {"text": ZOHO_JOB_PAGE})())
    assert scan.job_text(out["jobs"][0]["url"]).startswith('Ship "LLM" features')


PAGE = "https://acme.example/careers/"
SCANNED = {"site": "Acme", "method": "page text (AI)", "total": 3, "matching": 2, "jobs": [
    {"title": "Python Developer", "location": "Kochi", "url": "https://acme.example/jobs/python-developer/",
     "company": "Acme", "matches": True},
    {"title": "Software Engineer", "location": "Kochi", "url": PAGE, "company": "Acme", "matches": True,
     "description": "Inline posting text."},
    {"title": "Sales Manager", "location": "Kochi", "url": "https://acme.example/jobs/sales/", "company": "Acme",
     "matches": False},
]}


def test_fetch_careers_opens_only_new_matching_jobs(monkeypatch):
    opened = []
    monkeypatch.setattr(scan, "scan", lambda url: SCANNED)
    monkeypatch.setattr(scan, "job_text", lambda url: opened.append(url) or "Full posting.")
    monkeypatch.setattr(scan.time, "sleep", lambda s: None)
    listed, jobs = scan.fetch_careers({"url": PAGE, "company": "Acme Corp"}, seen=lambda i: False)
    assert listed == 3 and opened == ["https://acme.example/jobs/python-developer/"]
    assert [(j["role_title"], j["jd_raw"], j["external_job_id"]) for j in jobs] == [
        ("Python Developer", "Full posting.", "https://acme.example/jobs/python-developer/"),
        ("Software Engineer", "Inline posting text.", PAGE + "#software engineer")]
    assert {j["company"] for j in jobs} == {"Acme Corp"} and {j["source"] for j in jobs} == {"careers"}
    opened.clear()
    _, jobs = scan.fetch_careers(PAGE, seen=lambda i: True)
    assert jobs == [] and opened == []  # already known: nothing opened
    assert len(scan.careers_id(PAGE, {"url": "https://a.example/" + "x" * 200, "title": "t"})) == 40


def test_find_new_jobs_reads_zoho_and_careers_pages_and_skips_broken_ones(monkeypatch, tmp_path):
    import app.main as main
    from app.config import settings
    cfg = tmp_path / "companies.json"
    cfg.write_text(json.dumps({"zohorecruit": ["down.zohorecruit.in", "keyvalue.zohorecruit.in"],
                               "careers": ["https://broken.example/", PAGE]}))
    monkeypatch.setattr(settings, "companies_path", str(cfg))

    def zoho(site, seen, keep):
        if site.startswith("down"):
            raise LookupError("gone")
        jobs = boards.parse_zoho_page(ZOHO_PAGE, boards.zoho_url(site))
        return len(jobs), [j for j in jobs if not seen(j["external_job_id"]) and keep(j["role_title"], j["location"])]

    def careers(entry, seen):
        if "broken" in entry:
            raise scan.ScanError("blocked")
        return 3, [{"source": "careers", "external_job_id": "c1", "company": "Acme", "role_title": "Python Developer",
                    "location": "Kochi", "jd_raw": "x", "apply_url": "https://acme.example/jobs/1",
                    "ats_platform": "careers"}] if not seen("c1") else []

    monkeypatch.setattr(main, "fetch_zohorecruit", zoho)
    monkeypatch.setattr(scan, "fetch_careers", careers)
    monkeypatch.setattr(main, "load_profile",
                        lambda: {"preferences": {**PREFS, "titles": PREFS["titles"] + ["python developer"]}})
    c = TestClient(main.app)
    assert c.post("/ingest").json() == {"fetched": 6, "new_after_filter": 3}  # 2 Zoho matches + 1 careers job
    assert c.post("/ingest").json()["new_after_filter"] == 0  # known: not added again
