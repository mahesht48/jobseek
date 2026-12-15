# Job Agent
Personal tool (single user) that finds jobs on public Greenhouse/Lever JSON endpoints,
scores them against profile.json, tailors a resume PDF, and fills application forms
with a human approving every submission.

## Stack
Python 3.11, FastAPI, SQLAlchemy 2.0, PostgreSQL (docker compose), Playwright, WeasyPrint, Anthropic SDK.

## Hard rules
- Job sources: public ATS APIs (Greenhouse, Lever, Ashby, SmartRecruiters, Workable via
  apply.workable.com/api/v1/widget/accounts/{slug}?details=true), plus public job pages whose robots.txt allows it
  (currently Infopark, UL CyberPark, Amazon, Zoho Recruit career sites, and the company careers pages listed under
  "careers" in companies.json): read politely, only new listings, never behind a login.
  NEVER scrape LinkedIn, Naukri or Indeed, and never bypass captchas or bot protection.
- Form filler is dry-run by default; submit only when submit=true is passed explicitly.
- Emails are sent only from a Send button the user presses after checking the recipient, email and CV
  (with a confirm). Never send automatically, in bulk, or on a schedule.
- Tailoring may only rephrase facts in profile.json. Never add skills, numbers, or employers.
- Keep changes small. Run the code and tests before saying something works.
- No new dependencies without asking me first.

## Commands
- Run API: uvicorn app.main:app --reload
- Tests: pytest -q    