"""Greenhouse form filler. Default is DRY RUN: fills, screenshots, stops before Submit."""
from pathlib import Path
from typing import Callable

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from ..config import settings
from ..llm import ask
from ..profile import profile_for_jd

FIELD_MAP = {
    "#first_name": lambda p: p["personal"]["first_name"],
    "#last_name": lambda p: p["personal"]["last_name"],
    "#email": lambda p: p["personal"]["email"],
    "#phone": lambda p: p["personal"]["phone"],
}


def apply(url: str, profile: dict, resume_pdf: str, job_id: int, submit: bool = False,
          wait_for_close: bool = False, on_filled: Callable[[dict], None] | None = None) -> dict:
    """When it stops before Submit, `on_filled` gets the result right away; with `wait_for_close`
    the window then stays open until the user closes the tab."""
    profile = profile_for_jd(profile, "")  # no JD here: conditional skills stay out of form answers
    shots = Path(settings.output_dir) / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    shot = str(shots / f"job_{job_id}.png")
    manual: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)  # visible so you can intervene on captchas
        page = browser.new_page()
        page.goto(url, wait_until="domcontentloaded")

        if page.locator("iframe[src*='greenhouse']").count():
            page.goto(page.locator("iframe[src*='greenhouse']").first.get_attribute("src"))

        for sel, getter in FIELD_MAP.items():
            if page.locator(sel).count():
                page.fill(sel, getter(profile))

        up = page.locator("input[type=file]").first
        if up.count():
            up.set_input_files(resume_pdf)

        # Custom questions: answer free-text from profile, flag everything else
        for q in page.locator("#custom_fields .field, .field").all():
            label = (q.locator("label").first.inner_text() if q.locator("label").count() else "").strip()
            box = q.locator("textarea, input[type=text]").first
            if not label or not box.count() or box.input_value():
                continue
            if any(k in label.lower() for k in ("first name", "last name", "email", "phone")):
                continue
            ans = ask(
                "Answer a job application question using ONLY this profile. If the profile lacks the answer, reply exactly: UNKNOWN.",
                f"PROFILE: {profile}\n\nQUESTION: {label}",
                max_tokens=300,
            ).strip()
            if ans == "UNKNOWN":
                manual.append(label)
            else:
                box.fill(ans)

        if page.locator("iframe[src*='recaptcha'], .g-recaptcha, .h-captcha").count():
            manual.append("CAPTCHA present")

        page.screenshot(path=shot, full_page=True)

        if manual or not submit:
            res = {"status": "NEEDS_MANUAL" if manual else "DRY_RUN", "unresolved": manual, "screenshot": shot}
            if on_filled:
                on_filled(res)
            try:
                if wait_for_close:
                    page.wait_for_event("close", timeout=0)
                browser.close()
            except PlaywrightError:  # user closed the whole window; nothing left to close
                pass
            return res

        page.click("button[type=submit], #submit_app")
        page.wait_for_load_state("networkidle")
        page.screenshot(path=shot, full_page=True)
        browser.close()
        return {"status": "SUBMITTED", "unresolved": [], "screenshot": shot}
