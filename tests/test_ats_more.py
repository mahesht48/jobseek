"""Ashby and SmartRecruiters readers, and the UAE relocation note. No network: _get is faked."""
import copy

import pytest

from app.ingest import boards
from app.profile import profile_for_jd
from app.tailor import tailor as tailor_mod

ASHBY = {"jobs": [
    {"id": "b52d240f-2ccb-4aea-800b-623e9ca8ae09", "title": "Backend Engineer, Payments Platform", "location": "Dubai",
     "secondaryLocations": [{"location": "Abu Dhabi"}], "isRemote": False, "isListed": True,
     "descriptionPlain": "Build payments in Python.", "jobUrl": "https://jobs.ashbyhq.com/ziina/b52d240f-2ccb-4aea-800b-623e9ca8ae09"},
    {"id": "00000000-0000-0000-0000-000000000001", "title": "Full-Stack Engineer", "location": "", "isRemote": True,
     "isListed": True, "descriptionPlain": "TypeScript.", "jobUrl": "https://jobs.ashbyhq.com/ziina/1"},
    {"id": "00000000-0000-0000-0000-000000000002", "title": "Hidden", "location": "Dubai", "isListed": False,
     "descriptionPlain": "x", "jobUrl": "u"},
]}


def test_ashby_maps_jobs_and_drops_unlisted(monkeypatch):
    monkeypatch.setattr(boards, "_get", lambda url: ASHBY)
    jobs = boards.fetch_ashby("ziina")
    assert [j["role_title"] for j in jobs] == ["Backend Engineer, Payments Platform", "Full-Stack Engineer"]
    assert jobs[0]["location"] == "Dubai; Abu Dhabi" and jobs[0]["source"] == "ashby"
    assert jobs[0]["jd_raw"] == "Build payments in Python." and jobs[0]["company"] == "ziina"
    assert jobs[1]["location"] == "Remote"
    assert boards.fetch_ashby_job("ziina", ASHBY["jobs"][0]["id"])["role_title"].startswith("Backend")
    with pytest.raises(LookupError):
        boards.fetch_ashby_job("ziina", ASHBY["jobs"][2]["id"])


def _sr_posting(i, name, city, country, brand="talabat"):
    return {"id": str(i), "name": name, "ref": f"https://api.smartrecruiters.com/v1/companies/deliveryhero/postings/{i}",
            "company": {"name": "Delivery Hero"},
            "location": {"city": city, "country": country, "remote": False, "fullLocation": f"{city}, {country}"},
            "customField": [{"fieldLabel": "Brands", "valueLabel": brand}]}


def test_smartrecruiters_filters_before_opening_details(monkeypatch):
    page1 = [_sr_posting(i, "Account Manager", "Berlin", "Germany") for i in range(98)]
    page1 += [_sr_posting(100, "Software Engineer I - Backend", "Dubai", "United Arab Emirates"),
              _sr_posting(101, "Software Engineer I - Backend", "Dubai", "United Arab Emirates")]
    page2 = [_sr_posting(200, "Software Engineer", "Singapore", "Singapore", brand="foodpanda")]
    fetched = []

    def fake_get(url):
        fetched.append(url)
        if "country=in" in url:
            return {"content": []}  # no India postings on this board
        if "offset=0" in url:
            return {"content": page1}
        if "offset=100" in url:
            return {"content": page2}
        p = next(x for x in page1 + page2 if url.endswith("/" + x["id"]))
        return {**p, "postingUrl": f"https://jobs.smartrecruiters.com/DeliveryHero/{p['id']}-x",
                "jobAd": {"sections": {"jobDescription": {"title": "Job Description", "text": "<p>Go and Python</p>"}}}}

    monkeypatch.setattr(boards, "_get", fake_get)
    listed, jobs = boards.fetch_smartrecruiters(
        "deliveryhero", seen=lambda i: i == "101",
        keep=lambda title, loc: "Engineer" in title and "Dubai" in loc)
    # India: one empty page; UAE: two list pages (the second is short); then one detail page
    assert listed == 101 and len(fetched) == 4
    lists = [u for u in fetched if "/postings?" in u]
    assert ["country=in" in u for u in lists] == [True, False, False] and all("country=ae" in u for u in lists[1:])
    (job,) = jobs
    assert job["company"] == "talabat" and job["location"] == "Dubai, United Arab Emirates"
    assert job["source"] == "smartrecruiters" and "Go and Python" in job["jd_raw"]
    assert job["apply_url"] == "https://jobs.smartrecruiters.com/DeliveryHero/100-x"


def test_parse_ats_url_new_platforms():
    assert boards.parse_ats_url("https://jobs.ashbyhq.com/ziina/b52d240f-2ccb-4aea-800b-623e9ca8ae09") == \
        ("ashby", "ziina", "b52d240f-2ccb-4aea-800b-623e9ca8ae09")
    assert boards.parse_ats_url(
        "https://jobs.smartrecruiters.com/DeliveryHero/744000162723199-software-engineer-l-backend") == \
        ("smartrecruiters", "DeliveryHero", "744000162723199")
    assert boards.parse_ats_url("https://www.bayt.com/en/uae/jobs/x-123/") is None


PROFILE = {
    "personal": {"first_name": "A", "last_name": "B"},
    "skills": ["Python"],
    "projects": [{"name": "Platform", "stack": ["Python"], "bullets": ["Built it."]}],
    "preferences": {"relocation_notes": [{"note": "Open to relocating to the UAE (Dubai / Abu Dhabi).",
                                          "only_if_location_mentions": ["dubai", "abu dhabi", "uae"]}]},
}


def test_relocation_note_only_for_uae_locations():
    original = copy.deepcopy(PROFILE)
    assert profile_for_jd(PROFILE, "", "Dubai, United Arab Emirates")["relocation"].startswith("Open to relocating")
    assert profile_for_jd(PROFILE, "", "ABU DHABI")["relocation"]
    assert "relocation" not in profile_for_jd(PROFILE, "", "Infopark, Kochi, Kerala")
    assert "relocation" not in profile_for_jd(PROFILE, "Our clients are in Dubai.", "Bengaluru")  # JD text ignored
    assert "relocation_notes" not in profile_for_jd(PROFILE, "", "Dubai")["preferences"]
    assert PROFILE == original


@pytest.mark.parametrize("cover, location, expected_tail", [
    ("Dear Hiring Team,\n\nI'd like to apply.", "Dubai", "I am open to relocating to the UAE (Dubai / Abu Dhabi)."),
    ("Dear Hiring Team,\n\nI'm happy to relocate to Dubai.", "Dubai", "I'm happy to relocate to Dubai."),
    ("Dear Hiring Team,\n\nI'd like to apply.", "Kochi", "I'd like to apply."),
])
def test_cover_email_mentions_relocation_for_uae_jobs(monkeypatch, cover, location, expected_tail):
    seen = {}
    monkeypatch.setattr(tailor_mod, "ask_json", lambda *a, **k: {
        "summary": "S", "skills": ["Python"], "projects": [{"name": "Platform", "stack": ["Python"], "bullets": ["Built it."]}]})
    monkeypatch.setattr(tailor_mod, "ask", lambda system, user, **k: seen.update(user=user) or cover)
    monkeypatch.setattr(tailor_mod, "render_pdf", lambda html, path, **k: seen.update(html=html))
    out = tailor_mod.tailor(PROFILE, "Backend Engineer", "Ziina", "Python.", job_id=7, location=location)
    assert out["cover_letter"].endswith(expected_tail)
    assert ("Open to relocating to the UAE" in seen["html"]) is (location == "Dubai")  # CV line, UAE only
