import json
from pathlib import Path

import pytest

from app.ingest.boards import passes_filter

PREFS = {
    "titles": ["software engineer", "sde", "ai engineer", "full stack"],
    "locations": ["india", "remote", "bengaluru", "kochi"],
    "exclude_title_words": ["senior", "sr", "lead", "intern", "iii"],
}


@pytest.mark.parametrize("title, loc, keep", [
    ("Software Engineer", "Bengaluru", True),                       # city without "India"
    ("SDE II - AI", "Bengaluru", True),
    ("Python SDE-III", "Bengaluru", False),                          # level excluded
    ("Software Engineer - Internal Tools", "India", True),           # "intern" is not "Internal"
    ("Security Engineer Intern", "Bengaluru", False),
    ("Sr Software Engineer", "India", False),                        # "sr" without a dot
    ("Software Engineer, Leadership Tools", "India", True),          # "lead" is not "Leadership"
    ("Software Engineer", "Remote", True),                           # plain remote
    ("Software Engineer", "Remote - India", True),
    ("Software Engineer", "Remote, APAC", True),
    ("Software Engineer", "Remote, Canada; Remote, United States", False),
    ("Software Engineer", "US-Remote", False),
    ("Software Engineer", "Hyderabad", False),                       # not in the location list
    ("Software Engineer", "", True),                                 # unknown location: keep for review
    ("Data Scientist", "India", False),                              # title not wanted
])
def test_passes_filter(title, loc, keep):
    assert passes_filter({"role_title": title, "location": loc}, PREFS) is keep


def test_real_profile_cities():
    """Only Kochi, Kozhikode, Bengaluru, Mysuru, Hyderabad, Pune, Mumbai (plus remote India/APAC)."""
    path = Path(__file__).resolve().parents[1] / "profile.json"
    if not path.exists():
        pytest.skip("no profile.json")
    prefs = json.loads(path.read_text("utf-8"))["preferences"]
    ok =lambda loc: passes_filter({"role_title": "Software Engineer", "location": loc}, prefs)
    for loc in ["Kochi, Kerala", "Infopark, Kochi, Kerala", "UL CyberPark, Kozhikode, Kerala", "Calicut",
                "Bengaluru, India", "Bangalore", "Mysuru", "Hyderabad, Telangana, India", "Pune", "Navi Mumbai",
                "Remote - India", "Remote", "Dubai", "Dubai, United Arab Emirates", "Abu Dhabi"]:
        assert ok(loc), loc
    for loc in ["Gurugram", "Noida , Uttar Pradesh , India", "Chennai", "Thiruvananthapuram", "India", "Delhi NCR",
                "Riyadh, Saudi Arabia", "Sharjah"]:
        assert not ok(loc), loc
    assert not passes_filter({"role_title": "Software Engineer - UAE National", "location": "Dubai"}, prefs)
    assert passes_filter({"role_title": "Software Dev Engineer II", "location": "Bengaluru, Karnataka, IND"}, prefs)


def test_custom_remote_regions():
    prefs = {**PREFS, "remote_ok_regions": ["emea"]}
    assert passes_filter({"role_title": "Software Engineer", "location": "Remote - EMEA"}, prefs)
    assert not passes_filter({"role_title": "Software Engineer", "location": "Remote - APAC"}, prefs)
