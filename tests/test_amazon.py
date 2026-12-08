"""Amazon reader: no network, _get is faked."""
from app.ingest import amazon


def _job(i, title="Software Dev Engineer II", city="Bengaluru, Karnataka, IND", **extra):
    return {"id_icims": str(i), "title": title, "normalized_location": city, "company_name": "Amazon Dev Center India",
            "description": "<p>Build services.</p>", "basic_qualifications": "- 2+ years of coding",
            "preferred_qualifications": "", "job_path": f"/en/jobs/{i}/x", "university_job": None,
            "is_intern": False, **extra}


def test_fetch_amazon(monkeypatch):
    india_p1 = [_job(i, title="Account Manager") for i in range(96)]
    india_p1 += [_job(1000), _job(1001), _job(1002, university_job=True), _job(1003, is_intern="true")]
    india_p2 = [_job(2000, city="Chennai, Tamil Nadu, IND"), _job(2001, city="Hyderabad, Telangana, IND")]
    uae = [_job(3000, city="Dubai, Dubai, ARE")]
    calls = []

    def fake_get(params):
        calls.append((params["country"], params["offset"]))
        if params["country"] == "ARE":
            return {"jobs": uae}
        return {"jobs": india_p1 if params["offset"] == 0 else india_p2}

    monkeypatch.setattr(amazon, "_get", fake_get)
    monkeypatch.setattr(amazon.time, "sleep", lambda s: None)
    listed, jobs = amazon.fetch_amazon(
        seen=lambda i: i == "1001",
        keep=lambda title, loc: "Engineer" in title and "Chennai" not in loc)
    assert calls == [("IND", 0), ("IND", 100), ("ARE", 0)]  # stops at the short page, both countries
    assert listed == 103
    assert [j["external_job_id"] for j in jobs] == ["1000", "2001", "3000"]  # seen, campus, intern, Chennai skipped
    j = jobs[0]
    assert j["source"] == "amazon" and j["company"] == "Amazon"
    assert j["location"] == "Bengaluru, Karnataka, IND" and j["apply_url"] == "https://www.amazon.jobs/en/jobs/1000/x"
    assert "Build services." in j["jd_raw"] and "Basic qualifications\n- 2+ years of coding" in j["jd_raw"]
    assert "Preferred qualifications" not in j["jd_raw"]
