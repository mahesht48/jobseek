"""Find which companies the app can read: try each name on the five public job-board APIs.

    python -m app.ingest.discover swiggy boschgroup oracle          # report only
    python -m app.ingest.discover swiggy boschgroup oracle --add    # also add matches to companies.json

A name is the company's board ID, usually its name in lower case (e.g. "boschgroup", "servicenow").
Companies on Workday or their own careers portal can't be read: paste their jobs with "Add job".
"""
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from ..config import settings
from ..profile import load_profile
from . import boards

PLATFORMS = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable")


def _sr_list(company: str) -> list[dict]:
    """Title + location of a SmartRecruiters board's India/UAE postings (list API only, no detail pages)."""
    out = []
    for country in boards.SR_COUNTRIES:
        for page in range(boards.SR_MAX_PAGES):
            content = boards._get(f"{boards.SR_API}/{company}/postings?country={country}&limit={boards.SR_PAGE}"
                                  f"&offset={page * boards.SR_PAGE}").get("content", [])
            out += [{"role_title": p["name"], "location": boards._sr_location(p.get("location") or {})}
                    for p in content]
            if len(content) < boards.SR_PAGE:
                break
    return out


LISTERS = {
    "greenhouse": lambda n: boards.fetch_greenhouse(n),
    "lever": lambda n: boards.fetch_lever(n),
    "ashby": lambda n: boards.fetch_ashby(n),
    "smartrecruiters": _sr_list,
    "workable": lambda n: boards.fetch_workable(n),
}


THROTTLED = -1  # "jobs listed" value meaning Workable refused to answer (429)
_throttled = threading.Event()


def probe(name: str, prefs: dict) -> list[tuple[str, str, int, int]]:
    """[(platform, name, jobs listed, jobs passing your filter)] for every board this name has.
    Workable is asked last, and only for names not found elsewhere: it throttles after a burst of unknown
    names, and once it has, it isn't asked again in this run (more requests only extend the wait)."""
    found = []
    for platform in PLATFORMS:
        if platform == "workable" and (found or _throttled.is_set()):
            if not found:
                found.append(("workable", name, THROTTLED, 0))
            continue
        try:
            jobs = LISTERS[platform](name)
        except boards.WorkableThrottled:
            _throttled.set()
            found.append(("workable", name, THROTTLED, 0))
            continue
        except Exception:  # 404 / not on this platform / network hiccup
            continue
        if jobs:
            found.append((platform, name, len(jobs), sum(boards.passes_filter(j, prefs) for j in jobs)))
    return found


def add_to_companies(boards_found: list[tuple[str, str, int, int]], path: str) -> list[str]:
    """Add boards with at least one matching job to companies.json. Returns what was added."""
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    added = []
    for platform, name, _, matching in boards_found:
        current = cfg.setdefault(platform, [])
        if matching and name not in current:
            current.append(name)
            current.sort()
            added.append(f"{platform}:{name}")
    if added:
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(cfg, indent=2) + "\n")
    return added


def main(argv: list[str]) -> int:
    add = "--add" in argv
    names = [a.strip().lower() for a in argv if not a.startswith("--")]
    if not names:
        print(__doc__)
        return 2
    prefs = load_profile()["preferences"]
    _throttled.clear()
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = dict(zip(names, ex.map(lambda n: probe(n, prefs), names)))
    for name, found in results.items():
        if not found:
            print(f"{name:22} not on Greenhouse/Lever/Ashby/SmartRecruiters/Workable (use Add job)")
        for platform, _, total, matching in found:
            if total == THROTTLED:
                print(f"{name:22} {platform:16} not checked: Workable is throttling; try this name again in a few minutes")
            else:
                print(f"{name:22} {platform:16} {total:5} jobs, {matching:4} match your titles and cities")
    if add:
        added = add_to_companies([b for found in results.values() for b in found], settings.companies_path)
        print(f"\nAdded to {settings.companies_path}: {', '.join(added) if added else 'nothing new'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
