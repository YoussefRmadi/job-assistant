# job-assistant

A personal job-application assistant that automates the repetitive parts of a job search
while keeping **you** in control of everything important.

It finds and imports postings, deduplicates them, extracts requirements, scores each job
against your profile and resume with an **explainable** 0–100 fit score, drafts grounded
materials, opens supported applications in a real browser, autofills what it can map
confidently, flags everything else — and **stops before the final Submit**. You review and
click Submit yourself. It is deliberately *not* a bulk-apply bot.

---

## Contents

- [What it does](#what-it-does)
- [Safety behaviour](#safety-behaviour)
- [Architecture](#architecture)
- [Setup](#setup)
- [Configuration (.env)](#configuration-env)
- [Profile setup](#profile-setup)
- [Everyday workflow](#everyday-workflow)
- [Command reference](#command-reference)
- [Scoring](#scoring)
- [Screening-answer memory](#screening-answer-memory)
- [LLM features](#llm-features)
- [Logs and privacy](#logs-and-privacy)
- [Testing and linting](#testing-and-linting)
- [Troubleshooting](#troubleshooting)
- [Limitations](#limitations)

---

## What it does

| Step | How |
|---|---|
| Find/import jobs | Greenhouse & Lever public APIs (single URL or a whole company board), any page with schema.org `JobPosting` data, or pasted text |
| Store & deduplicate | SQLite; duplicates detected by canonical URL, source posting id, content hash, and company + title + near-identical text |
| Extract structure | Required/preferred skills, years of experience, education, salary, work mode, employment type (deterministic; optionally refined by an LLM with grounding checks) |
| Score & explain | Weighted components (title, skills, experience, education, location, remote, employment type, salary, industry) with strengths, gaps and "needs your input" |
| Tailor materials | Optional grounded cover letter (LLM), always a draft |
| Autofill | Playwright + site adapters (Greenhouse, Lever, generic fallback) using label/role-based selectors |
| Screening questions | Reusable answer memory with `AUTO_APPROVED` / `REVIEW_REQUIRED` / `NEVER_AUTOFILL`; LLM drafts for open-ended questions (never auto-approved) |
| Review | Terminal summary + colour-coded highlights and a banner in the browser; waits on the filled form |
| Track | Statuses, dates, resume version, cover letter version, every answer used, notes, status history; duplicate applications blocked |

## Safety behaviour

- **Never submits.** No code path clicks Submit. While the assistant is filling, a
  `SubmissionLock` blocks all form `submit` events, `form.submit()`, `requestSubmit()` and
  clicks on submit-like controls (defence against accidental Enter-key/implicit
  submission). Every control helper refuses to touch a submit control. The lock is
  released before the page is handed to you. Submit buttons are outlined in purple so you
  know what *you* click.
- **Never invents facts.** Missing profile data is reported as unknown and asked for.
  Nothing guesses employers, titles, dates, degrees, certifications, accomplishments,
  technologies, years of experience, salary history, clearances or work authorization.
- **Sensitive questions are not auto-answered** (disability, veteran status, gender,
  race/ethnicity, sexual orientation, age, criminal history, salary expectations,
  conflicts of interest, non-competes, background/drug checks, clearances, attestations
  and legal agreements). They are filled **only** if you stored an explicit answer marked
  `auto_approved` — and are still listed in every review summary. Work authorization and
  sponsorship are answered from explicit profile facts **only** for unambiguous yes/no
  questions about a country listed in your profile; anything else is flagged.
- **LLM output is grounded and never auto-approved.** Every writing prompt contains an
  explicit anti-hallucination rule block; the model must answer `REQUIRES_USER_INPUT` when
  it cannot answer truthfully from your data. Generated text is scanned for skills you
  never listed and flagged.
- **No evasion.** No CAPTCHA solving, stealth fingerprinting, anti-bot bypasses or
  credential handling. If a site refuses automated access, you get the manual import path.
- **Duplicates are blocked.** You can't prepare an application for a job already marked
  applied (or a same-company, same-title job) without an explicit `--allow-similar`.

## Architecture

```
job_assistant/
  cli/            Typer app, split per command group (setup, profile/resume, job, apply, tracking)
  config.py       Settings from env/.env (pydantic; secrets are SecretStr)
  errors.py       Exception hierarchy — every expected error has a message + optional hint
  models/         Pydantic domain schemas: profile, resume, job, match, forms, enums
  database/       SQLAlchemy 2.0 engine/session, normalized ORM tables, repositories
  resume/         PDF/TXT import (original preserved byte-for-byte), heuristic structuring
  ingestion/      Source adapters (greenhouse, lever, web JSON-LD), registry, dedup, service
  extraction/     Heuristic requirement extraction + LLM refinement pipeline
  matching/       Skill vocabulary, component scorers, configurable weights, engine
  llm/            Provider interface, providers (anthropic, openai_compatible, disabled),
                  prompts (guardrails), grounding checks, high-level service
  answers/        Question classifier (sensitivity-aware) and answer memory lookup
  browser/        Playwright session, DOM form inspector, locators, controls,
                  submission safety, review overlay, adapters/ (base, greenhouse, lever, generic)
  application/    Field mapping (fill/draft/flag decisions), state machine, materials,
                  review summary, orchestration service
  utils/          Structured logging with redaction, text normalization, polite HTTP client
data/             Your local data (git-ignored except the *.example.json files)
tests/            Offline test suite (mocked HTTP/LLM, local HTML fixtures for the browser)
```

Deviations from the originally suggested layout, and why:

- **`cli/` is a package**, not one `cli.py`, to keep command groups small and focused.
- **`extraction/`** is separate from `ingestion/`: fetching a posting and understanding it
  are different concerns (and extraction is re-run by `job reextract`).
- **`answers/`** holds question classification and answer memory, used by both the field
  mapper and the CLI.
- **`resume/`** is its own package rather than living under `models/`.

### Key flows

```
job add URL ─▶ ingestion.registry picks source ─▶ RawJobPosting ─▶ dedup ─▶ extraction ─▶ SQLite

apply JOB ─▶ duplicate checks ─▶ adapter.open ─▶ [SubmissionLock]
            inspect_application ─▶ FieldMapper (profile / answer memory / LLM draft / flag)
            fill_application ─▶ validate_application ─▶ [lock released]
            prepare_for_review (highlights + banner) ─▶ record ready_for_review
            ─▶ terminal summary ─▶ YOU review & submit ─▶ tell the CLI ─▶ record applied
```

### Database schema (normalized)

`companies` 1–* `jobs` *–* `skills` (via `job_skills` with `required`/`preferred`);
`jobs` 1–1 `applications` 1–* `application_answers`; `jobs` 1–* `status_events`,
`cover_letters`; `resumes` (versioned originals); `saved_answers` (answer memory).

### Adding a source or an ATS

- New job source: subclass `UrlJobSource` or `BoardJobSource` in `ingestion/`, register it
  in `ingestion/registry.py`.
- New ATS: subclass `ApplicationAdapter` in `browser/adapters/`, set `form_selectors` and
  `field_hints` (element id/name → question category), override `application_url` /
  `after_upload` if needed, and register it in `browser/adapters/registry.py` before the
  generic adapter.

## Setup

Requirements: **Python 3.12+** and [uv](https://docs.astral.sh/uv/) (recommended) or pip.

```bash
# 1. Get the code
cd "job searcher"

# 2. Create the virtualenv and install (the anthropic extra is optional)
uv sync --extra anthropic

# 3. Install the Playwright browser (Chromium, ~150 MB)
uv run playwright install chromium

# 4. Initialize local data (creates data/, the DB, data/profile.json and .env)
uv run job-assistant init
```

Using pip instead of uv:

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[anthropic]" pytest ruff
playwright install chromium
job-assistant init
```

All commands below use `uv run job-assistant ...`; with an activated venv you can drop
`uv run`. `python -m job_assistant` also works.

## Configuration (.env)

`init` copies `.env.example` to `.env` (git-ignored). Everything works with the LLM
disabled.

| Variable | Default | Meaning |
|---|---|---|
| `JOB_ASSISTANT_DATA_DIR` | `./data` | Database, resumes, generated files, logs, browser profile |
| `JOB_ASSISTANT_DATABASE_URL` | `sqlite:///<data>/job_assistant.db` | SQLAlchemy URL |
| `JOB_ASSISTANT_PROFILE_PATH` | `<data>/profile.json` | Your profile |
| `JOB_ASSISTANT_SCORING_WEIGHTS_PATH` | `<data>/scoring_weights.json` | Optional weight overrides |
| `LLM_PROVIDER` | `none` | `none`, `anthropic`, or `openai_compatible` |
| `LLM_MODEL` | provider default (`claude-opus-5` for anthropic) | Model name |
| `ANTHROPIC_API_KEY` | – | Needed for `anthropic` |
| `ANTHROPIC_REFUSAL_FALLBACK` | `true` | Server-side refusal fallback on models that support it |
| `OPENAI_API_KEY`, `OPENAI_BASE_URL` | – / OpenAI | Any OpenAI-compatible endpoint (OpenAI, Ollama, LM Studio, OpenRouter, vLLM...) |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_TOKENS` | `120`, `16000` | LLM request limits |
| `BROWSER_HEADLESS` | `false` | Keep `false` — you need to see the form to review it |
| `BROWSER_USE_PERSISTENT_PROFILE` | `false` | Reuse a Chromium profile so logins persist |
| `BROWSER_PROFILE_DIR` | `<data>/browser_profile` | Holds cookies/sessions (git-ignored — keep private) |
| `BROWSER_SLOW_MO_MS`, `BROWSER_TIMEOUT_MS` | `50`, `15000` | Browser pacing/timeouts |
| `LOG_LEVEL`, `CONSOLE_LOG_LEVEL` | `INFO`, `WARNING` | File log level / terminal log level |

Check the LLM configuration with:

```bash
uv run job-assistant llm check
```

## Profile setup

Edit `data/profile.json` (created from [data/profile.example.json](data/profile.example.json)).
Every field is optional — **leave unknowns as `null` or `[]`**; the assistant reports them
instead of guessing. Supported fields: name, preferred first name, email, phone, location
(city/state/country), links (LinkedIn/GitHub/portfolio), headline, summary, years of
experience, skills, certifications, education, work history, work authorization
(`authorized_countries`, `requires_sponsorship`), and preferences (desired/excluded titles,
desired locations, remote/hybrid/on-site, minimum salary, employment types, industries of
interest/to avoid, willingness to relocate, earliest start date).

```bash
uv run job-assistant profile validate
uv run job-assistant profile show        # also lists fields still unknown
```

Profile values that are *preferences* (e.g. `minimum_salary`) are used for ranking only and
are **never** typed into a form. To answer salary questions automatically you must store an
explicit answer (see [answer memory](#screening-answer-memory)).

## Everyday workflow

The first milestone flow:

```bash
uv run job-assistant init
uv run job-assistant resume import ./resume.pdf
uv run job-assistant job add "https://job-boards.greenhouse.io/<company>/jobs/<id>"
uv run job-assistant job rank
uv run job-assistant job show 1
uv run job-assistant apply 1
```

### Resume import

```bash
uv run job-assistant resume import ./resume.pdf --label "backend-2026"
uv run job-assistant resume list
uv run job-assistant resume show            # structured sections + detected skills
uv run job-assistant resume activate 2      # choose which version applications use
```

PDF (text-based), `.txt` and `.md` are supported. The original file is copied unchanged to
`data/resumes/` and is what gets uploaded to applications. Re-importing an identical file
reactivates the existing version. Skills found on the resume count for matching.

### Adding jobs

```bash
# Greenhouse / Lever posting URLs (public APIs), or any page with schema.org JobPosting data
uv run job-assistant job add "https://jobs.lever.co/<company>/<posting-id>"
uv run job-assistant job add "https://careers.example.com/jobs/123" --company "Example"

# Import a whole public board, filtered by your desired titles (or --keyword ...)
uv run job-assistant job import-board greenhouse <board-token>
uv run job-assistant job import-board lever <company-slug> -k "backend" -k "platform" --limit 20

# Anything else: paste it (reads a file, or stdin)
uv run job-assistant job paste --title "Data Engineer" --company "Globex" \
    --url "https://globex.example/jobs/9" --location "Austin, TX" -f posting.txt
```

`job add` refines extraction with the LLM when one is configured (`--no-llm` to skip).

### Ranking and inspecting

```bash
uv run job-assistant job rank                 # score unscored open jobs, show ranking
uv run job-assistant job rank --rescore       # after editing your profile/weights/resume
uv run job-assistant job rank --explain-llm 5 # add an LLM narrative for the top 5
uv run job-assistant job show 1               # requirements + full explanation + breakdown
uv run job-assistant job list --by-score --min-score 60
uv run job-assistant job skip 4 --note "on-site only"
```

### Starting an application

```bash
uv run job-assistant apply 1                    # autofill, flag, stop before submit
uv run job-assistant apply 1 --cover-letter     # also draft a grounded cover letter (LLM)
uv run job-assistant apply 1 --persistent       # reuse your logged-in browser profile
uv run job-assistant apply 1 --url "<form url>" # override the application URL
uv run job-assistant apply 1 --no-llm           # no LLM drafts for open questions
```

What happens:

1. Duplicate checks (already applied? same company + title already applied?).
2. Chromium opens the application; the form is inspected (custom dropdowns are opened
   just to read their options, then closed without choosing).
3. Each field gets a decision: **filled** (profile/approved answer), **draft** (LLM or
   `review_required` answer — check the wording), **needs review**, **sensitive**, or
   skipped (optional and unknown).
4. Fields are filled under the submission lock, then validated (values that didn't stick,
   required fields still empty, error messages on the page).
5. The browser highlights fields — green = filled, orange = draft, red = you must answer —
   and shows a banner. The terminal prints the review summary:

```
Company: / Role: / Fit score: / Application URL:
Resume: / Cover letter:
Automatically filled fields ...
Generated answers — check wording ...
Fields requiring review ...
NOTHING HAS BEEN SUBMITTED.
```

6. The browser stays open. Review everything, fix what you want, **click Submit
   yourself**, then answer in the terminal: `a` (I submitted), `n` (not yet — stays
   `ready_for_review`), or `s` (skip). If the page shows a confirmation, the CLI offers to
   mark it applied.
7. If LLM drafts were used, you're asked whether to save them to answer memory
   (default: don't save; never saved as approved unless you choose so).

### Tracking

```bash
uv run job-assistant applications list
uv run job-assistant applications show 1          # answers used + status history
uv run job-assistant applications mark-applied 7 --note "applied via referral portal"
uv run job-assistant applications status 1 interviewing
uv run job-assistant applications note 1 "Recruiter call Friday"
```

Statuses: `discovered → reviewing → prepared → ready_for_review → applied →
interviewing → offer`, plus `skipped`, `rejected`, `withdrawn`. Illegal transitions (e.g.
`applied → prepared`) are rejected.

## Command reference

```
job-assistant init [--force-profile]
job-assistant profile show [--json] | validate
job-assistant resume import PATH [--label] | list | show [ID] | activate ID
job-assistant job add URL [--company] [--llm/--no-llm]
job-assistant job paste --title --company [--url] [--application-url] [--location] [-f FILE]
job-assistant job import-board {greenhouse|lever} BOARD [-k KEYWORD]... [--all-titles] [--limit]
job-assistant job list [-s STATUS]... [--min-score] [--by-score] [--limit]
job-assistant job rank [--rescore] [--explain-llm N] [--limit] [--all]
job-assistant job show ID | status ID STATUS [--note] | skip ID | reextract ID [--llm/--no-llm]
job-assistant apply ID [--url] [--cover-letter] [--llm/--no-llm] [--headless/--headed]
                       [--persistent/--no-persistent] [--allow-similar]
job-assistant applications list | show ID | mark-applied ID | status ID STATUS | note ID TEXT
job-assistant answers list [--category] | add | set-policy ID POLICY | delete ID
job-assistant answers classify "QUESTION" | categories
job-assistant llm check
```

Every command has `--help`.

## Scoring

Each component scores 0–1 and is weighted; the result is scaled to 0–100.

| Component | Default weight | Notes |
|---|---|---|
| title | 20 | Token overlap with desired titles (seniority words ignored) |
| required_skills | 25 | Share of required skills found in profile/work history/resume |
| preferred_skills | 8 | Share of preferred skills — a missing one is a mild gap, never a rejection |
| experience | 12 | Graded shortfall below the stated minimum |
| education | 5 | Degree level vs. requirement (below → 0.3, postings often accept equivalents) |
| location | 8 | City/region match; remote roles satisfy it if you accept remote |
| remote | 8 | Remote/hybrid/on-site vs. your preference |
| employment_type | 4 | Full-time/contract/... vs. your preference |
| salary | 6 | Top of range vs. your minimum |
| industry | 4 | Interests/avoid list vs. posting text |

Rules: components you have no preference for are excluded; information the *job* doesn't
state counts as neutral (0.6, configurable) and is listed under "Needs your input" or as an
unknown; excluded titles cap the score at 15 and avoided industries at 25.

Override weights by copying `data/scoring_weights.example.json` to
`data/scoring_weights.json` and editing it, then `job rank --rescore`.

## Screening-answer memory

```bash
uv run job-assistant answers add --question "How did you hear about this job?" \
    --answer "Company website" --policy auto_approved --reuse-for-category
uv run job-assistant answers add --question "What are your salary expectations?" \
    --answer "Open to discussing a competitive range" --policy review_required
uv run job-assistant answers add --question "Gender" --answer "Decline To Self Identify" \
    --category gender --policy auto_approved --reuse-for-category
uv run job-assistant answers list
uv run job-assistant answers set-policy 2 never_autofill
uv run job-assistant answers classify "Are you a protected veteran?"
```

| Policy | Behaviour |
|---|---|
| `auto_approved` | Filled automatically; still listed in the review summary |
| `review_required` | Filled as a **draft** (orange) — for sensitive categories, only *suggested*, not filled |
| `never_autofill` | Never filled; always flagged |

Matching: exact question text, then near-identical wording in the same category, then
(if you opted in with `--reuse-for-category`) any question of the same category.
Company-specific open questions ("Why Acme?") are never reused by category. For dropdowns,
the stored answer must match one of the options, otherwise the field is flagged.

## LLM features

Provider-agnostic: application code only depends on `LLMProvider.complete()`.

- `anthropic` — official SDK (`uv sync --extra anthropic`), default model `claude-opus-5`,
  structured JSON via `output_config`, refusal handling.
- `openai_compatible` — plain HTTP to any `/chat/completions` endpoint (set
  `OPENAI_BASE_URL`, e.g. `http://localhost:11434/v1` for Ollama).
- `none` — LLM features fail loudly with a clear message; deterministic features work.

Used for: requirement extraction (skills the model reports but that don't appear in the
posting are dropped), fit narratives (`job rank --explain-llm`), cover letters
(`apply --cover-letter`, saved under `data/generated/cover_letters/`), and drafts for
open-ended screening questions. Every writing prompt includes profile + resume + posting
as delimited data and the anti-hallucination rules in `llm/prompts.py`.

## Logs and privacy

- Structured JSON logs: `data/logs/job_assistant.log` (field labels, categories, locator
  strategies, selector misses and fill failures — useful for debugging a site).
- Values typed into forms are not logged; API keys, tokens, cookies, passwords, emails and
  phone numbers are redacted defensively.
- `data/` (profile, database, resumes, generated files, logs, browser profile) and `.env`
  are git-ignored. Only the `*.example.json` files in `data/` are tracked.

For selector debugging, set `LOG_LEVEL=DEBUG` and look for `locator_miss`,
`locator_failed`, `field_fill_failed` and `form_field` events.

## Testing and linting

```bash
uv run pytest                 # full offline suite (browser tests use local HTML fixtures)
uv run pytest -m "not browser"  # skip the Chromium tests
uv run ruff check .
uv run ruff format .
```

No test needs the network or a real LLM: HTTP uses `httpx.MockTransport`, the LLM is a fake
provider, and browser tests drive headless Chromium against `tests/fixtures/*.html`
(Greenhouse-like and Lever-like forms whose Submit buttons record if they ever fire).
Browser tests are skipped automatically if Chromium isn't installed.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Chromium for Playwright is not installed` | `uv run playwright install chromium` |
| `Profile not found` / validation errors | `uv run job-assistant init`, then fix the fields listed by `profile validate` |
| `refused automated access (HTTP 403)` or CAPTCHA page | The site blocks bots; use `job paste` with the posting text and `--application-url` |
| `No machine-readable job posting found` | Page has no JSON-LD; use `job paste` |
| `No application form found on this page` | Pass the form URL: `apply ID --url <url>` (some sites need login or an "Apply" click first — use `--persistent` and log in once) |
| A field wasn't filled | See "Fields requiring review" and `data/logs/job_assistant.log` (`field_fill_failed`, `locator_failed`) |
| Dropdown value not chosen | The stored/profile value didn't match exactly one option; pick it manually or store an answer with the exact option text |
| `LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is not set` | Add the key to `.env`, or set `LLM_PROVIDER=none` |
| Duplicate application refused | Intended. If it's truly a different opening, use `apply ID --allow-similar` |
| Garbled characters in the Windows terminal | Use Windows Terminal, or set `PYTHONIOENCODING=utf-8` |
| Scanned (image) PDF resume | Export a text-based PDF or provide a `.txt` copy |

## Limitations

- Only Greenhouse and Lever have site adapters; the generic adapter fills one page of a
  standard form and will not navigate multi-step wizards (Workday, iCIMS, Taleo...).
- Greenhouse *education* sections and location/phone-country widgets that use
  search-as-you-type dropdowns may need manual selection; they're flagged when not set.
- Lever's location autocomplete may require picking a suggestion after the text is filled.
- Company career pages that embed Greenhouse are supported only when the board token is
  detectable (the `gh_jid` + embed script pattern); otherwise use the hosted board URL.
- Skill detection is vocabulary-based (`matching/skills.py`); unusual tools need to be
  added there (or rely on LLM extraction, which is grounded against the posting text).
- Industry matching is keyword-based on the posting text.
- Resume structuring is heuristic (sections by headings). The original file is always what
  gets uploaded.
- LLM drafts you edit in the browser are not read back; answer memory stores the draft
  text only if you choose to save it.
- There is intentionally **no** auto-submit, CAPTCHA handling, or anti-bot evasion.
