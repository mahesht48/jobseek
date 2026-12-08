"""Board finder: no network, the platform listers are faked."""
import json

from app.ingest import discover

PREFS = {"titles": ["software engineer"], "locations": ["bengaluru"], "exclude_title_words": []}
BOARDS = {
    ("greenhouse", "acme"): [{"role_title": "Software Engineer", "location": "Bengaluru"},
                             {"role_title": "Software Engineer", "location": "London"}],
    ("smartrecruiters", "acme"): [{"role_title": "Sales Manager", "location": "Bengaluru"}],
    ("lever", "beta"): [{"role_title": "Software Engineer", "location": "Bengaluru"}],
}


def _fake_listers(monkeypatch):
    def lister(platform):
        def f(name):
            if (platform, name) not in BOARDS:
                raise RuntimeError("404")
            return BOARDS[(platform, name)]
        return f
    monkeypatch.setattr(discover, "LISTERS", {p: lister(p) for p in discover.PLATFORMS})


def test_probe_counts_jobs_and_matches(monkeypatch):
    _fake_listers(monkeypatch)
    assert discover.probe("acme", PREFS) == [("greenhouse", "acme", 2, 1), ("smartrecruiters", "acme", 1, 0)]
    assert discover.probe("oracle", PREFS) == []


def test_add_writes_only_boards_with_matches(monkeypatch, tmp_path, capsys):
    _fake_listers(monkeypatch)
    monkeypatch.setattr(discover, "load_profile", lambda: {"preferences": PREFS})
    path = tmp_path / "companies.json"
    path.write_text(json.dumps({"greenhouse": ["zeta"], "lever": ["beta"]}))
    monkeypatch.setattr(discover.settings, "companies_path", str(path))

    assert discover.main(["acme", "beta", "oracle", "--add"]) == 0
    out = capsys.readouterr().out
    assert "oracle" in out and "use Add job" in out and "1 match your titles and cities" in out
    cfg = json.loads(path.read_text())
    assert cfg["greenhouse"] == ["acme", "zeta"]  # sorted, added
    assert cfg["lever"] == ["beta"]  # already there: no duplicate
    assert "smartrecruiters" not in cfg or "acme" not in cfg["smartrecruiters"]  # no matching jobs: not added

    assert discover.main(["acme"]) == 0  # without --add nothing is written
    assert json.loads(path.read_text()) == cfg
