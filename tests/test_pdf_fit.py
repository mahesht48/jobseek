"""max_pages: a document a little past its page limit is zoomed back within it; a much longer one keeps its
full size (readable beats short); without a limit nothing is shrunk."""
from app.pdf import page_count, render_pdf

PAGE = ("<!doctype html><html><head><style>@page {{ size: A4; margin: 10mm; }} body {{ margin: 0; }}"
        "div {{ height: {h}mm; }}</style></head><body><div></div></body></html>")


def _pages(tmp_path, height_mm, max_pages):
    out = tmp_path / "cv.pdf"
    render_pdf(PAGE.format(h=height_mm), str(out), max_pages=max_pages)
    return page_count(out.read_bytes())


def test_page_limit(tmp_path):
    assert _pages(tmp_path, 285, max_pages=None) == 2   # 277mm printable per page: a little over one
    assert _pages(tmp_path, 285, max_pages=2) == 2      # two pages are allowed: left at full size
    assert _pages(tmp_path, 285, max_pages=1) == 1      # a one-page limit zooms it onto one
    assert _pages(tmp_path, 560, max_pages=2) == 2      # a little past two: zoomed onto two
    assert _pages(tmp_path, 700, max_pages=2) == 3      # far past: full size, not tiny text
