import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.ingest import boards, manual

JD = ("We are hiring an AI Engineer to build RAG pipelines and agentic workflows in Python and TypeScript. "
      "You will own LLM features end to end, from retrieval to evaluation. Requirements: 2+ years of "
      "backend experience, FastAPI or NestJS, PostgreSQL. Send your resume to careers@acme.in")


@pytest.mark.parametrize("url, expected", [
    ("https://boards.greenhouse.io/stripe/jobs/7215012", ("greenhouse", "stripe", "7215012")),
    ("https://job-boards.greenhouse.io/gitlab/jobs/8123456?gh_src=x", ("greenhouse", "gitlab", "8123456")),
    ("https://job-boards.eu.greenhouse.io/acme/jobs/42", ("greenhouse", "acme", "42")),
    ("https://jobs.lever.co/paytm/0f4c2b1e-1234-4abc-9def-0123456789ab", ("lever", "paytm", "0f4c2b1e-1234-4abc-9def-0123456789ab")),
    ("https://www.linkedin.com/jobs/view/4012345678", None),
    ("https://in.indeed.com/viewjob?jk=abc", None),
    ("", None),
])
def test_parse_ats_url(url, expected):
    assert boards.parse_ats_url(url) == expected


def test_lever_job_includes_requirements_lists():
    job = boards._lever_job({
        "id": "x", "text": "Backend Engineer", "hostedUrl": "https://jobs.lever.co/a/x",
        "descriptionPlain": "About us.", "additionalPlain": "Perks.",
        "lists": [{"text": "Requirements", "content": "<li>3+ years Python</li><li>PostgreSQL</li>"}],
    }, "acme")
    assert "About us." in job["jd_raw"] and "Requirements\n3+ years Python" in job["jd_raw"] and "Perks." in job["jd_raw"]


def test_site_of():
    assert manual.site_of("https://www.linkedin.com/jobs/view/1") == "linkedin"
    assert manual.site_of("https://in.indeed.com/viewjob?jk=1") == "indeed"
    assert manual.site_of("https://careers.acme.in/job/1") == "other"
    assert manual.site_of("") == "pasted"


@pytest.fixture
def client(monkeypatch):
    def never_fetch(*a):
        raise AssertionError("must not fetch")
    monkeypatch.setattr(boards, "fetch_greenhouse_job", never_fetch)
    monkeypatch.setattr(boards, "fetch_lever_job", never_fetch)
    monkeypatch.setattr(manual, "extract_meta", lambda d: {"title": "AI Engineer", "company": "Acme", "location": "Kochi"})
    return TestClient(main.app)


def test_pasted_description_with_linkedin_link(client):
    r = client.post("/api/jobs", json={"url": "https://www.linkedin.com/jobs/view/4012345678", "description": JD})
    assert r.status_code == 200 and r.json()["existing"] is False
    job = r.json()["job"]
    assert (job["role"], job["company"], job["location"]) == ("AI Engineer", "Acme", "Kochi")
    assert job["stage"] == "new" and job["source"] == "manual" and job["ats"] == "linkedin"
    assert job["posting_url"] == "https://www.linkedin.com/jobs/view/4012345678"
    again = client.post("/api/jobs", json={"url": "https://www.linkedin.com/jobs/view/4012345678/", "description": JD})
    assert again.json()["existing"] is True and again.json()["job"]["id"] == job["id"]


def test_same_text_pasted_again_without_link_is_a_duplicate(client, monkeypatch):
    first = client.post("/api/jobs", json={"url": "https://www.linkedin.com/jobs/view/1", "description": JD}).json()
    # no title/company typed and no AI call needed: the duplicate is found first
    monkeypatch.setattr(manual, "extract_meta", lambda d: (_ for _ in ()).throw(AssertionError("no AI call")))
    again = client.post("/api/jobs", json={"description": "  " + JD.replace(". ", ".\n\n") + "\n"}).json()
    assert again["existing"] is True and again["job"]["id"] == first["job"]["id"]
    by_link = client.post("/api/jobs", json={"url": "https://www.linkedin.com/jobs/view/1/"}).json()
    assert by_link["existing"] is True and by_link["job"]["id"] == first["job"]["id"]
    monkeypatch.setattr(manual, "extract_meta", lambda d: {"title": "AI Engineer", "company": "Acme", "location": ""})
    other = client.post("/api/jobs", json={"description": JD + " Also Go."}).json()
    assert other["existing"] is False


def test_typed_title_and_company_are_not_overwritten(client, monkeypatch):
    monkeypatch.setattr(manual, "extract_meta", lambda d: (_ for _ in ()).throw(AssertionError("not needed")))
    job = client.post("/api/jobs", json={"description": JD, "title": "Gen AI Developer", "company": "Beta"}).json()["job"]
    assert (job["role"], job["company"], job["ats"], job["posting_url"]) == ("Gen AI Developer", "Beta", "pasted", None)


def test_linkedin_link_alone_is_never_fetched(client):
    r = client.post("/api/jobs", json={"url": "https://www.linkedin.com/jobs/view/4012345678"})
    assert r.status_code == 422 and "LinkedIn pages aren't read automatically" in r.json()["detail"]
    other = client.post("/api/jobs", json={"url": "https://careers.acme.in/jobs/1"})
    assert "Pages from that site pages" not in other.json()["detail"] and "aren't read automatically" in other.json()["detail"]


def test_validation_messages(client, monkeypatch):
    assert "full job description" in client.post("/api/jobs", json={"description": "Short."}).json()["detail"]
    assert "http" in client.post("/api/jobs", json={"url": "linkedin.com/x", "description": JD}).json()["detail"]
    monkeypatch.setattr(manual, "extract_meta", lambda d: {"title": "", "company": "", "location": ""})
    assert "Fill them in" in client.post("/api/jobs", json={"description": JD + " v2"}).json()["detail"]
    monkeypatch.setattr(manual, "extract_meta", lambda d: (_ for _ in ()).throw(RuntimeError("503 high demand")))
    r = client.post("/api/jobs", json={"description": JD + " v3"})
    assert r.status_code == 502 and "fill in the title and company" in r.json()["detail"]


def test_greenhouse_link_is_read_from_public_api_and_dedupes(client, monkeypatch):
    calls = []

    def fake(token, job_id):
        calls.append((token, job_id))
        return {"source": "greenhouse", "external_job_id": job_id, "company": token, "role_title": "Software Engineer",
                "location": "Bengaluru", "jd_raw": JD, "apply_url": f"https://boards.greenhouse.io/{token}/jobs/{job_id}",
                "ats_platform": "greenhouse"}

    monkeypatch.setattr(boards, "fetch_greenhouse_job", fake)
    first = client.post("/api/jobs", json={"url": "https://boards.greenhouse.io/stripe/jobs/7215012"}).json()
    assert calls == [("stripe", "7215012")] and first["existing"] is False
    assert first["job"]["ats"] == "greenhouse" and first["job"]["role"] == "Software Engineer"
    # same job pasted with its description instead: same identity, so no duplicate
    second = client.post("/api/jobs", json={"url": "https://boards.greenhouse.io/stripe/jobs/7215012", "description": JD})
    assert second.json()["existing"] is True and len(calls) == 1


def test_added_job_can_be_prepared(client, monkeypatch):
    import app.api as api
    from pathlib import Path
    from app.config import settings

    def fake_tailor(profile, title, company, jd, job_id, **k):
        pdf = Path(settings.output_dir) / "resumes" / f"job_{job_id}.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF")
        return {"resume_path": str(pdf), "cover_letter": "Dear Hiring Team,\n\nHello."}

    monkeypatch.setattr(api, "score_job", lambda p, t, jd, **k: {"score": 85, "rationale": "Strong."})
    monkeypatch.setattr(api, "tailor", fake_tailor)
    jid = client.post("/api/jobs", json={"description": JD}).json()["job"]["id"]
    job = client.post(f"/api/jobs/{jid}/prepare").json()
    assert job["prepared"] and job["stage"] == "ready" and job["email"]["to"] == "careers@acme.in"
