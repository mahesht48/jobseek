"""Workable public widget API: one request per account, descriptions included. No network: _get is faked."""
from app.ingest import boards, discover, scan

FEED = {"name": "Acme AI", "jobs": [
    {"title": "AI Engineer", "shortcode": "AB12CD", "telecommuting": False, "url": "https://apply.workable.com/j/AB12CD",
     "city": "Bengaluru", "state": "Karnataka", "country": "India", "description": "<p>Build <b>RAG</b> apps.</p>",
     "locations": [{"city": "Bengaluru", "region": "Karnataka", "country": "India", "hidden": False},
                   {"city": "Kochi", "region": "Kerala", "country": "India", "hidden": False},
                   {"city": "Secret", "region": "", "country": "India", "hidden": True}]},
    {"title": "AI Engineer", "shortcode": "AB12CD", "telecommuting": False, "url": "https://apply.workable.com/j/AB12CD",
     "locations": [{"city": "Kochi", "region": "Kerala", "country": "India"}]},  # same job listed again
    {"title": "Backend Engineer", "shortcode": "EF34GH", "telecommuting": True, "url": "https://apply.workable.com/j/EF34GH",
     "city": "", "state": "", "country": "", "locations": [], "description": "Python."},
    {"title": "Backend Engineer", "shortcode": "IJ56KL", "telecommuting": True, "url": "https://apply.workable.com/j/IJ56KL",
     "city": "Paris", "state": "", "country": "France", "locations": [], "description": "Python."},
    {"title": "Senior AI Engineer", "shortcode": "MN78OP", "telecommuting": False, "url": "https://apply.workable.com/j/MN78OP",
     "locations": [{"city": "Kochi", "region": "Kerala", "country": "India"}], "description": "x"},
]}

PREFS = {"titles": ["ai engineer", "backend engineer"], "locations": ["remote", "kochi", "bengaluru"],
         "exclude_title_words": ["senior"], "remote_ok_regions": ["india", "worldwide"]}


def _fake(monkeypatch):
    calls = []
    monkeypatch.setattr(boards, "_get", lambda url: calls.append(url) or FEED)
    monkeypatch.setattr(boards, "_workable_get", lambda url: calls.append(url) or FEED)
    return calls


def test_workable_jobs_are_mapped_deduplicated_and_remote_tagged(monkeypatch):
    calls = _fake(monkeypatch)
    jobs = boards.fetch_workable("acme")
    assert calls == ["https://apply.workable.com/api/v1/widget/accounts/acme?details=true"]
    assert [j["external_job_id"] for j in jobs] == ["AB12CD", "EF34GH", "IJ56KL", "MN78OP"]  # AB12CD once
    ai = jobs[0]
    assert ai == {"source": "workable", "external_job_id": "AB12CD", "company": "Acme AI", "role_title": "AI Engineer",
                  "location": "Bengaluru, Karnataka, India; Kochi, Kerala, India", "jd_raw": "Build \nRAG\n apps.",
                  "apply_url": "https://apply.workable.com/j/AB12CD", "ats_platform": "workable"}
    assert jobs[1]["location"] == "Remote" and jobs[2]["location"] == "Remote, Paris, France"
    # Your rules: remote anywhere-in-the-world passes, remote tied to Paris doesn't, Senior never does.
    assert [boards.passes_filter(j, PREFS) for j in jobs] == [True, True, False, False]


def test_workable_links_add_one_job(monkeypatch):
    _fake(monkeypatch)
    assert boards.parse_ats_url("https://apply.workable.com/acme/j/EF34GH/") == ("workable", "acme", "EF34GH")
    assert boards.fetch_one("workable", "acme", "ef34gh")["role_title"] == "Backend Engineer"
    try:
        boards.fetch_workable_job("acme", "ZZZZZZ")
        raise AssertionError("expected LookupError")
    except LookupError as e:
        assert "no longer listed" in str(e)


def test_discover_and_careers_page_check_know_workable(monkeypatch):
    _fake(monkeypatch)
    assert "workable" in discover.PLATFORMS
    found = [f for f in discover.probe("acme", PREFS) if f[0] == "workable"]
    assert found == [("workable", "acme", 4, 2)]
    jobs = scan._from_board("workable", "acme")
    assert jobs[0] == {"title": "AI Engineer", "location": "Bengaluru, Karnataka, India; Kochi, Kerala, India",
                       "url": "https://apply.workable.com/j/AB12CD", "company": "Acme AI"}


class _R:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise boards.httpx.HTTPStatusError(str(self.status_code), request=None, response=None)


def test_workable_requests_are_spaced_and_429_is_reported(monkeypatch):
    t = {"now": 100.0}
    slept = []
    monkeypatch.setattr(boards.time, "monotonic", lambda: t["now"])
    monkeypatch.setattr(boards.time, "sleep", lambda s: slept.append(s) or t.__setitem__("now", t["now"] + s))
    monkeypatch.setattr(boards, "_workable_last", 0.0)
    answers = iter([_R(200, FEED), _R(200, FEED), _R(429)])
    monkeypatch.setattr(boards.httpx, "get", lambda *a, **k: next(answers))
    boards.fetch_workable("a")
    boards.fetch_workable("b")
    assert slept == [boards.WORKABLE_GAP_S]  # the second request waited
    with __import__("pytest").raises(boards.WorkableThrottled, match="few minutes"):
        boards.fetch_workable("c")


def test_discover_asks_workable_last_and_stops_once_throttled(monkeypatch, capsys):
    asked = []

    def workable(n):
        asked.append(n)
        raise boards.WorkableThrottled("slow down")

    monkeypatch.setitem(discover.LISTERS, "greenhouse", lambda n: [{"role_title": "AI Engineer", "location": "Kochi"}]
                        if n == "onghouse" else (_ for _ in ()).throw(LookupError()))
    for p in ("lever", "ashby", "smartrecruiters"):
        monkeypatch.setitem(discover.LISTERS, p, lambda n: (_ for _ in ()).throw(LookupError()))
    monkeypatch.setitem(discover.LISTERS, "workable", workable)
    monkeypatch.setattr(discover, "load_profile", lambda: {"preferences": PREFS})
    discover.main(["onghouse", "first", "second"])
    out = capsys.readouterr().out
    assert asked == ["first"] or asked == ["second"]  # found elsewhere: not asked; after a 429: not asked again
    assert "onghouse               greenhouse" in out
    assert out.count("Workable is throttling") == 2 and "not on" not in out


def test_find_new_jobs_carries_on_when_workable_is_throttled(monkeypatch, tmp_path):
    import json

    from fastapi.testclient import TestClient

    import app.main as main
    from app.config import settings
    cfg = tmp_path / "companies.json"
    cfg.write_text(json.dumps({"workable": ["slow", "acme"]}))
    monkeypatch.setattr(settings, "companies_path", str(cfg))

    def fetch(a):
        if a == "slow":
            raise boards.WorkableThrottled("slow down")
        return [boards._workable_job(FEED["jobs"][0], "acme", "Acme AI")]

    monkeypatch.setattr(main, "fetch_workable", fetch)
    monkeypatch.setattr(main, "load_profile", lambda: {"preferences": PREFS})
    r = TestClient(main.app).post("/ingest").json()
    assert r["fetched"] == 1 and r["new_after_filter"] == 1
