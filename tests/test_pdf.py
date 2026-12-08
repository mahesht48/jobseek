import asyncio
import sys

import pytest

from app.pdf import render_pdf


@pytest.fixture
def reload_loop_policy():
    """What `uvicorn --reload` installs on Windows: a Selector loop policy, which can't start Chromium."""
    old = asyncio.get_event_loop_policy()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    yield
    asyncio.set_event_loop_policy(old)


def test_render_pdf_works_under_uvicorn_reload_policy(reload_loop_policy, tmp_path):
    out = tmp_path / "x.pdf"
    render_pdf("<html><body><h1>Hello PDF</h1></body></html>", str(out))
    assert out.read_bytes().startswith(b"%PDF")
