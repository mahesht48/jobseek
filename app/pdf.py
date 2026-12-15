"""HTML -> PDF with headless Chromium (Playwright). Real, selectable text.

Runs on its own event loop. On Windows that loop must be a Proactor loop: `uvicorn --reload`
installs the Selector loop policy, and a Selector loop can't start Chromium
(asyncio raises a bare NotImplementedError).
"""
import asyncio
import re
import sys
from pathlib import Path

from playwright.async_api import async_playwright


_PAGE = re.compile(rb"/Type\s*/Page[^s]")
# Smallest zoom used to keep a document within its page limit; below this the text reads too small.
MIN_ZOOM = 0.92


def page_count(pdf: bytes) -> int:
    return len(_PAGE.findall(pdf))


async def _render(html: str, pdf_path: str, max_pages: int | None) -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            page = await browser.new_page()
            await page.set_content(html, wait_until="load")
            pdf = await page.pdf(prefer_css_page_size=True, print_background=True)
            # A line or two past the page limit: shrink the whole document a little rather than spill onto
            # another page. Still over at MIN_ZOOM: keep the full-size version (readable beats short).
            zoom = 1.0
            while max_pages and page_count(pdf) > max_pages and zoom > MIN_ZOOM + 1e-9:
                zoom = round(zoom - 0.02, 2)
                await page.evaluate(f"document.body.style.zoom = '{zoom}'")
                smaller = await page.pdf(prefer_css_page_size=True, print_background=True)
                if page_count(smaller) <= max_pages:
                    pdf = smaller
            Path(pdf_path).write_bytes(pdf)
        finally:
            await browser.close()


def render_pdf(html: str, pdf_path: str, max_pages: int | None = None) -> None:
    """Call from synchronous code (FastAPI sync routes run in worker threads, scripts, tests).
    `max_pages`: zoom out (down to MIN_ZOOM) when the content runs just past that many pages."""
    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    try:
        loop.run_until_complete(_render(html, pdf_path, max_pages))
    finally:
        loop.close()
