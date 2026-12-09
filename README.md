# Job Agent

## Setup
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt                  # app deps + pytest (requirements.txt = app only)
playwright install chromium                          # used for form filling and resume PDFs
cp .env.example .env            # add ANTHROPIC_API_KEY
cp profile.example.json profile.json   # fill with REAL data only
cp companies.example.json companies.json   # then edit: board tokens, careers pages, ...
uvicorn app.main:app --reload
pytest -q
```

The database defaults to SQLite (`jobs.db` in the working directory). Postgres is optional:
`docker compose up -d`, then set `DATABASE_URL=postgresql+psycopg://jobs:jobs@localhost:5432/jobs` in `.env`.
Tables are created on startup; there are no migrations.

## Where jobs come from
`companies.json` lists the sources read by **Find new jobs** (`POST /ingest`):
- `greenhouse` / `lever` / `ashby` / `workable`: company board names, read through their public JSON APIs
  (Workable: the account name in `apply.workable.com/<name>/`; remote jobs are tagged "Remote").
- `smartrecruiters`: company IDs (e.g. `deliveryhero`, which includes Talabat in Dubai). The board is
  large, so postings are filtered on title and location first and only matches are opened.
- `pages`: public job pages, currently `infopark` (Infopark Kochi/Thrissur/Cherthala), `ulcyberpark`
  (UL CyberPark, Kozhikode) and `amazon` (amazon.jobs' public search JSON, India + UAE, campus and
  intern roles skipped). Read politely: every listing page, then a detail page, one per second, only
  for new jobs that pass your title/location filter and are not past their closing date.
  Code: `app/ingest/parks.py`, `app/ingest/amazon.py`.
- `zohorecruit`: Zoho Recruit career sites, as `keyvalue.zohorecruit.in` (portal `/jobs/Careers` assumed; give
  `name.zohorecruit.in/jobs/Other` for another portal). One request for the list, then one job page per second,
  only for new jobs that pass your filter (the list carries just a preview of each description).
- `careers`: company careers pages to watch, each a URL or `{"company": "InApp", "url": "..."}`. Read exactly like
  **Check a careers page** below (robots.txt honoured; pages without a known format cost one scoring-model call
  per run). New matching jobs are added with their description; a page that fails is skipped and logged.

### Check a careers page (in the app)
**Check a careers page** takes any company careers or job-search link (e.g. careers.ey.com search results,
a Greenhouse/Lever/Ashby/SmartRecruiters/Workable board, a "join us" page), lists the openings, marks the ones that
match your titles and cities, and adds the ones you pick to **Not scored**. Code: `app/ingest/scan.py`.
It honours robots.txt (including `*` patterns), refuses LinkedIn/Naukri/Indeed, and reports sites that block
automated requests (Workday, TCS) instead of working around them. Pages without a known format are read by
the scoring model (one call), and only titles that really appear on the page are kept.

### Finding more companies
Check whether a company's jobs can be read, and how many match your titles and cities:
```powershell
.\.venv\Scripts\python.exe -m app.ingest.discover databricks servicenow oracle          # report only
.\.venv\Scripts\python.exe -m app.ingest.discover databricks servicenow oracle --add    # also add to companies.json
```
Workable throttles a network that asks for many unknown names, so the finder asks Workable last, only for names
not found on another board, two seconds apart, and stops asking once Workable answers "too many requests" (those
names print "not checked"; try them again a few minutes later). Check a handful of names at a time.
The name is the company's board ID, usually its name in lower case (`boschgroup`, `nielseniq`). Many large
MNCs (Nvidia, Salesforce, Adobe, banks) use Workday, which blocks automated requests, and others (Google,
Microsoft, IBM, Oracle, TCS, Infosys) run their own portals. Those can't be read: paste their jobs with
**Add job**.

Locations come from `preferences.locations` in `profile.json`. For jobs whose location matches
`preferences.relocation_notes` (currently Dubai / Abu Dhabi), the CV and application email say you are open
to relocating; other jobs are unchanged.

LinkedIn, Indeed and Naukri (including NaukriGulf and Indeed UAE) are never read automatically, and neither
are Bayt, GulfTalent, Dubizzle or Wellfound: use **Add job** in the app and paste the description (and the
link, if you like). Greenhouse, Lever, Ashby, SmartRecruiters and Workable links can be added on their own.

## Choosing a model provider
Set `LLM_PROVIDER` in `.env`:
- `anthropic`: Claude through the official `anthropic` SDK.
- `openai`: any OpenAI-compatible `chat/completions` API (Gemini, OpenAI, OpenRouter, Groq, Ollama,
  LM Studio, ...). Also set `LLM_BASE_URL`; `.env.example` lists common ones.

`LLM_API_KEY` is the key for that provider. `MODEL` must be a model ID the provider serves. Run
`python -m app.llm models` to list them. `SCORING_MODEL` lets scoring use a cheaper model than
tailoring; leave it empty to use `MODEL` for both.

The anti-fabrication guard runs on every provider's output, but scoring quality and how reliably a
model returns clean JSON differ between models. Try a few jobs before trusting a new model.

## Frontend (React)
The app lives in `frontend/` (React, TypeScript, Vite, Tailwind, TanStack Query).

Run backend and frontend separately, each in its own terminal (Windows PowerShell shown):
```powershell
# Terminal 1: backend API on http://127.0.0.1:8000
cd f:\projects\job-agent\job-agent
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000 --reload
# Always the venv's Python: a plain `uvicorn` may be the system Python, which lacks the app's packages
# ("No module named 'anthropic'").

# Terminal 2: frontend on http://localhost:5173 (proxies /api, /ingest, /evaluate to :8000)
cd f:\projects\job-agent\job-agent\frontend
npm install      # first time only
npm run dev
```
Open http://localhost:5173. Stop either one with Ctrl+C. Start the backend first; if it isn't running,
the page says it can't reach the backend. Optional: `npm run build` writes `frontend/dist`, which the
backend then also serves at http://127.0.0.1:8000/ without the dev server.
Flow: **Find new jobs** → **Score 5 more** (80+ get a tailored CV and application email automatically;
any other job has **Prepare application**) → open the CV, copy the email, apply yourself → **Mark applied**.
`FOLLOWUP_DAYS` (default 3) later the server drafts a follow-up; it appears under **Follow-ups**: copy it,
send it, **Mark follow-up sent**. The server checks for due follow-ups every `FOLLOWUP_CHECK_SECONDS`
(default 900) while it runs. Nothing is ever submitted or sent automatically.

On networks that inspect HTTPS, `npm install` needs the CA bundle too:
`$env:NODE_EXTRA_CA_CERTS="<bundle>"; npm install`.

## Older server-rendered pages
- `/review`: pending and needs-manual jobs with Approve (dry run), Create Gmail draft, Mark submitted, Reject.
- `/applications`: every job found, with score, status, applied date, Gmail draft date and the reasons
  behind each score; `/applications.csv` downloads the same list.

## Sending applications (one click, after you check)
On a prepared job, check the CV and the email, check or type the **To** address, and press **Send email**:
after you confirm, it goes out from your Gmail with the CV attached, a copy lands in Gmail **Sent**, and the
job is marked applied. Follow-ups have the same **Send follow-up** button. Nothing is ever sent without
that click. Safeguards: one send per job, at most `DAILY_APPLY_CAP` a day, no privacy/no-reply addresses,
and an email that states a number or years of experience your profile doesn't is refused (press **Redo CV
and email**; new emails are fact-checked when written). Old follow-up drafts get your current signature.

## Gmail drafts
"Create Gmail draft" (on the older /review page) saves an email with your cover note and tailored resume to
your Gmail **Drafts** folder over IMAP. It never sends: open Gmail, check it and press Send yourself, then use Mark submitted.
"To" is filled only when the posting itself gives an application address (privacy/accommodation
contacts are ignored); otherwise add the recipient in Gmail. Setup: turn on 2-Step Verification,
create an App Password, and set `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD` in `.env`.

## Using it from your phone (Tailscale, private)
The app has no login of its own, so it is never put on the public internet. It listens only on this PC
(`127.0.0.1:8000`), and Tailscale gives it a private HTTPS link that opens only on devices signed in to
your Tailscale account:
```powershell
tailscale serve --bg 8000          # once; Tailscale remembers it across restarts
tailscale serve status             # shows the https://<pc>.<tailnet>.ts.net link
tailscale serve --https=443 off    # stop sharing
```
`run-server.ps1` starts the app for everyday use (no auto-reload; log in `logs\server.log`). The dry-run
browser for form filling still opens on the PC, not on the phone.

## Networks that inspect HTTPS
If antivirus or a corporate proxy re-signs HTTPS traffic, requests fail with
`CERTIFICATE_VERIFY_FAILED`. Export a CA bundle to a **persistent** path (not a temp folder) and point
`SSL_CERT_FILE` at it in `.env`; the job-board fetches and the Anthropic client both use it.
On Windows, from the activated venv, this combines certifi's roots with the Windows root store:
```powershell
python -c "import ssl, certifi, pathlib; p = pathlib.Path.home() / '.certs' / 'ca-bundle.pem'; p.parent.mkdir(exist_ok=True); p.write_text(open(certifi.where()).read() + ''.join(ssl.DER_cert_to_PEM_cert(c) for c, enc, _ in ssl.enum_certificates('ROOT') if enc == 'x509_asn')); print(p)"
```
Then `SSL_CERT_FILE=C:\Users\<you>\.certs\ca-bundle.pem`. Re-run it if the inspecting root certificate changes.
Tools outside the app need the same bundle: `pip install --cert <bundle> ...` and, for the Chromium download,
`$env:NODE_EXTRA_CA_CERTS="<bundle>"; playwright install chromium`.

## Flow
1. `POST /ingest`  pulls and filters jobs from companies.json
2. `POST /evaluate?limit=10`  scores, then tailors resumes for >= MIN_SCORE
3. `GET /review`  your queue, best first
4. `POST /evaluations/{id}/apply`  dry run: fills form, you check the browser
5. `POST /evaluations/{id}/apply?submit=true`  actually submits

## Not built yet
Lever/Ashby/Workday fillers, Gmail status sync, Next.js dashboard, follow-up reminders.
