"""IT-park page readers, against real pages saved in tests/fixtures/parks (no network)."""
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.ingest import parks

FIX = Path(__file__).parent / "fixtures" / "parks"


def raw(name: str) -> str:
    return (FIX / name).read_bytes().decode("utf-8", errors="cp1252_fallback")


def test_infopark_list():
    rows = parks.parse_infopark_list(raw("infopark_list.html"))
    assert len(rows) == 20
    first = rows[0]
    assert first["external_job_id"].isdigit() and first["role_title"] and first["company"]
    assert isinstance(first["posted"], date) and isinstance(first["apply_by"], date)
    assert first["apply_url"].startswith("https://infopark.in/company-jobs/details/")
    nine = next(r for r in rows if r["external_job_id"] == "26970")
    assert nine["company"] == "9Commerce Technologies" and nine["apply_by"] == date(2026, 12, 31)
    assert "–" in nine["role_title"] and "�" not in nine["role_title"]


def test_infopark_detail_has_description_and_apply_email():
    text = parks.parse_infopark_detail(raw("infopark_detail.html"))
    assert "Program Fee: Fee Applicable" in text and "hr@commerce9.io" in text
    assert "SOFTWARE DEVELOPMENT" not in text  # title removed; it is stored separately
    from app.apply.email_draft import application_address
    assert application_address(text) == "hr@commerce9.io"


def test_ul_list():
    rows = parks.parse_ul_list(raw("ul_list.html"))
    assert len(rows) == 5
    fs = next(r for r in rows if r["external_job_id"] == "1702")
    assert (fs["role_title"], fs["company"], fs["apply_by"]) == ("Full Stack Developer", "EQUAL ERP Private Limited", date(2026, 11, 30))
    assert fs["apply_url"] == "https://www.ulcyberpark.com/jobs/job_vacancy?job_id=1702"


def test_ul_detail_prefers_the_address_the_description_asks_for():
    text = parks.parse_ul_detail(raw("ul_detail.html"))
    assert "Laravel" in text and "Job Skills" in text and "�" not in text
    assert text.rstrip().endswith("Contact email for applications: info@equal.ae")
    from app.apply.email_draft import application_address
    assert application_address(text) == "hr.admin@tranetech.ae"


@pytest.fixture
def offline(monkeypatch):
    fetched = []
    pages = {parks.INFOPARK_LIST: "infopark_list.html", parks.UL_LIST: "ul_list.html"}

    def fake_get(url):
        fetched.append(url)
        if url in pages:
            return raw(pages[url])
        if "?page=" in url:
            return "<html></html>"  # no more pages
        return raw("ul_detail.html" if "ulcyberpark" in url else "infopark_detail.html")

    monkeypatch.setattr(parks, "_get", fake_get)
    monkeypatch.setattr(parks.time, "sleep", lambda s: None)
    return fetched


def test_fetch_opens_detail_pages_only_for_new_matching_open_jobs(offline):
    listed, jobs = parks.fetch_ulcyberpark(seen=lambda i: i == "1701", keep=lambda t, l: "Developer" in t,
                                            today=date(2026, 11, 23))
    assert listed == 5 and [j["external_job_id"] for j in jobs] == ["1702"]
    assert offline == [parks.UL_LIST, "https://www.ulcyberpark.com/jobs/job_vacancy?job_id=1702"]
    job = jobs[0]
    assert job["location"] == "UL CyberPark, Kozhikode, Kerala" and job["apply_by"] == date(2026, 11, 30)
    assert job["source"] == "ulcyberpark" and "Laravel" in job["jd_raw"]

    offline.clear()
    _, none = parks.fetch_ulcyberpark(seen=lambda i: False, keep=lambda t, l: True, today=date(2027, 1, 15))
    assert none == [] and offline == [parks.UL_LIST]  # all past their closing date: no detail pages


def test_fetch_infopark_reads_every_page_until_empty(offline):
    listed, jobs = parks.fetch_infopark(seen=lambda i: False, keep=lambda t, l: False, today=date(2026, 11, 23))
    assert listed == 20 and jobs == []
    assert offline == [parks.INFOPARK_LIST, parks.INFOPARK_LIST + "?page=2"]  # nothing matched: no detail pages
    offline.clear()
    parks.fetch_infopark(seen=lambda i: False, keep=lambda t, l: True, today=date(2030, 1, 1))
    assert all("details" not in u for u in offline)  # all past their closing date: no detail pages


def test_fetch_infopark_stops_when_the_site_repeats_its_last_page(offline, monkeypatch):
    monkeypatch.setattr(parks, "_get", lambda url: offline.append(url) or raw("infopark_list.html"))
    listed, _ = parks.fetch_infopark(seen=lambda i: False, keep=lambda t, l: False, today=date(2026, 11, 23))
    assert listed == 20 and len(offline) == 2


def test_ingest_reads_pages_from_companies_json(offline, monkeypatch, tmp_path):
    import json
    import app.main as main
    from app.config import settings
    cfg = tmp_path / "companies.json"
    cfg.write_text(json.dumps({"greenhouse": [], "lever": [], "pages": ["ulcyberpark"]}))
    monkeypatch.setattr(settings, "companies_path", str(cfg))
    monkeypatch.setattr(parks, "_today", lambda: date(2026, 11, 23))  # the day the fixtures were saved
    monkeypatch.setattr(main, "load_profile", lambda: {"preferences": {
        "titles": ["full stack"], "locations": ["kerala"], "exclude_title_words": []}})
    c = TestClient(main.app)
    assert c.post("/ingest").json() == {"fetched": 5, "new_after_filter": 1}
    job = next(j for j in c.get("/api/jobs").json() if j["source"] == "ulcyberpark")
    assert job["apply_by"] == "2026-11-30" and job["role"] == "Full Stack Developer"
    assert job["posting_url"] == "https://www.ulcyberpark.com/jobs/job_vacancy?job_id=1702"
    details_before = sum("job_vacancy" in u for u in offline)
    assert c.post("/ingest").json()["new_after_filter"] == 0
    assert sum("job_vacancy" in u for u in offline) == details_before  # known job: detail page not reopened
