"""HTML -> PDF with headless Chromium (Playwright). Real, selectable text.

Runs on its own event loop. On Windows that loop must be a Proactor loop: `uvicorn --reload`
installs the Selector loop policy, and a Selector loop can't start Chromium
(asyncio raises a bare NotImplementedError).
"""
import asyncio
import sys

from playwright.async_api import async_playwright


async def _render(html: str, pdf_path: str) -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            page = await browser.new_page()
            await page.set_content(html, wait_until="load")
            await page.pdf(path=pdf_path, prefer_css_page_size=True, print_background=True)
        finally:
            await browser.close()


def render_pdf(html: str, pdf_path: str) -> None:
    """Call from synchronous code (FastAPI sync routes run in worker threads, scripts, tests)."""
    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    try:
        loop.run_until_complete(_render(html, pdf_path))
    finally:
        loop.close()
