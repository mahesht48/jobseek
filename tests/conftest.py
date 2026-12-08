import os
import tempfile
from pathlib import Path

# Settings are read once when app.config is imported, so point them at throwaway files first.
# Environment variables take precedence over a developer's .env.
_tmp = Path(tempfile.mkdtemp(prefix="job-agent-tests-"))
os.environ.update(
    DATABASE_URL=f"sqlite:///{(_tmp / 'test.db').as_posix()}",
    PROFILE_PATH=str(Path(__file__).resolve().parents[1] / "profile.example.json"),
    COMPANIES_PATH=str(_tmp / "companies.json"),
    OUTPUT_DIR=str(_tmp / "output"),
    ANTHROPIC_API_KEY="",
    LLM_PROVIDER="anthropic",  # tests never use the developer's real provider or key
    LLM_BASE_URL="",
    LLM_API_KEY="",
    MODEL="claude-sonnet-5-5",
    SCORING_MODEL="",
    SSL_CERT_FILE="",
    FOLLOWUP_CHECK_SECONDS="0",  # no background follow-up loop during tests
    MIN_SCORE="60",
    AUTO_PREPARE_SCORE="75",
    GMAIL_ADDRESS="",  # tests never touch the developer's real mailbox
    GMAIL_APP_PASSWORD="",
)
(_tmp / "companies.json").write_text('{"greenhouse": ["acme"], "lever": ["beta"]}')

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    from app import models  # noqa: F401  (registers tables)
    from app.db import Base, engine

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
