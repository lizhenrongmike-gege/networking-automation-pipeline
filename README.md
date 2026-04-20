# Networking Automation Pipeline

Automated networking pipeline: parses JDs, discovers verified contacts, generates personalized outreach drafts.

Given a spreadsheet of target jobs, the pipeline ingests each job description, identifies real people at the company across five outreach personas (hiring manager, recruiter, peer, senior IC, alumni), verifies their work emails, researches each recipient, and writes a personalized cold email as a Gmail draft for human review.

---

## How it works

```
   batch_jds.xlsx
        │
        ▼
┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐
│  Stage 1         │    │  Stage 1.5       │    │  Stage 2         │
│  JD Parsing      │───▶│  Contact         │───▶│  Enrichment      │
│  + Company       │    │  Discovery       │    │  (LinkedIn data) │
│  Resolution      │    │  (5 personas)    │    │                  │
└──────────────────┘    └──────────────────┘    └──────────────────┘
                                │                        │
                                ▼                        ▼
                        ┌──────────────────┐    ┌──────────────────┐
                        │  Email           │    │  Stage 3         │
                        │  Verification    │    │  Pre-email       │
                        │  (NLP + SMTP)    │    │  Research        │
                        └──────────────────┘    └──────────────────┘
                                                         │
                                                         ▼
                                                ┌──────────────────┐
                                                │  Stage 4         │
                                                │  Email           │
                                                │  Generation      │
                                                │  (LLM)           │
                                                └──────────────────┘
                                                         │
                                                         ▼
                                                  Gmail drafts
                                                  (HITL review)
```

### Pipeline stages

1. **JD parsing & company resolution** (`jd_parser.py`, `main.py`)
   Extracts role, requirements, and company from each row. Uses a three-tier fallback to fix bad input (Column A → LLM-extracted → URL-derived) so ATS platform names like "Careers" or "Workforcenow" don't poison downstream stages.

2. **Contact discovery** (`discovery_api.py`)
   Searches Tavily and Vertex AI Search for LinkedIn profiles matching each of five personas. LLM-verifies each candidate is currently at the target company. Discovers and verifies work emails via NLP pattern detection + SMTP/BillionVerify check.

3. **Enrichment** (`enrichment_router.py`, `brightdata_enricher.py`, `voyager_enricher.py`, `paid_api_enricher.py`)
   Multi-route LinkedIn profile enrichment with circuit breakers and daily quotas. Bright Data REST is the primary route; Voyager, paid APIs, and the LinkedIn MCP server are optional fallbacks.

4. **Pre-email research** (`pre_email_research.py`)
   Per-recipient research: company news, recipient details, recent activity. Used as context for the email generator.

5. **Email generation** (`email_generator.py`)
   Persona-specific LLM prompts produce a subject + body per recipient. Uses Pydantic structured output for reliability.

6. **Drafting** (`gmail_scheduler.py`, `gmail_auth.py`)
   Creates each email as a Gmail draft via the Gmail API. Nothing is sent automatically — every draft requires human review and send.

### Speed

The pipeline parallelizes contact discovery (5 personas concurrently), enrichment (5 workers), pre-email research (5 workers), and email generation (4 workers). A 14-company batch typically completes in ~28 minutes.

---

## Setup

### Requirements
- Python 3.11+
- Gmail account with API access enabled
- API keys for: OpenAI, Tavily, Vertex AI Search, BillionVerify, Bright Data (or alternative enrichment provider)

### Install

```bash
git clone https://github.com/lizhenrongmike-gege/networking-automation-pipeline.git
cd networking-automation-pipeline
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### Configure

```bash
cp .env.example .env
# Fill in your API keys in .env
```

You also need:
- **`credentials.json`** — Gmail OAuth client credentials. Download from Google Cloud Console (APIs & Services → Credentials → OAuth 2.0 Client ID → Desktop app). Place at the repo root.
- **`user_profile.json`** — Your professional profile (used to personalize emails). The email generator reads `name`, `email`, `phone`, `linkedin_url`, and `education.university` from this file and substitutes them into every generated email's signature and body. **If this file is missing, the generator falls back to inert placeholders (`you@example.com`, `linkedin.com/in/your-handle`, blank phone) — drafts will still generate but signatures will be unusable until you create the file.** Format:
  ```json
  {
    "name": "Your Name",
    "email": "you@example.com",
    "phone": "+1-555-555-5555",
    "linkedin_url": "linkedin.com/in/your-handle",
    "education": { "university": "Your University" },
    "current_role": "...",
    "background_summary": "...",
    "key_accomplishments": ["...", "..."]
  }
  ```
- **`career_ledger.yaml`** — Optional structured accomplishments ledger; the email generator pulls relevant proof points from this.

### Prepare input

Create an Excel file (default path: `~/Downloads/resume_tailoring_skill/inputs/batch_jds.xlsx`) with these columns:

| Column | Description |
|---|---|
| `company` | Company name (or URL — the resolver handles ATS platform garbage) |
| `job_url` | Link to the JD |
| `job_description` | Full JD text |

Edit the path at the bottom of `main.py` if you want a different location.

---

## Run

```bash
python main.py
```

First run will open a browser window to authorize Gmail OAuth. Subsequent runs reuse `token.json`.

Drafts land in your Gmail Drafts folder. **Nothing is sent automatically.** Review each draft, edit as needed, then send manually.

---

## Route configuration

Every external API is gated by a route toggle in `.env`. Set `ENABLE_<ROUTE>=true|false|unset`:

- `true` — force enable (still requires credentials)
- `false` — force disable
- unset — auto-detect from whether credentials exist

This lets you run with only the routes you actually have API keys for. See `route_config.py` for the full list.

---

## Project layout

```
.
├── main.py                    # Pipeline orchestrator
├── jd_parser.py               # JD parsing + company name resolution
├── discovery_api.py           # Contact discovery (Tavily + Vertex AI)
├── enrichment_router.py       # Multi-route LinkedIn enrichment
├── brightdata_enricher.py     # Bright Data REST enricher
├── voyager_enricher.py        # LinkedIn Voyager API enricher
├── linkedin_enricher.py       # Legacy LinkedIn enricher
├── paid_api_enricher.py       # Paid API enricher (netrows/apollo)
├── pre_email_research.py      # Per-recipient research
├── email_generator.py         # LLM email generation
├── gmail_auth.py              # Gmail OAuth
├── gmail_scheduler.py         # Gmail draft creation
├── route_config.py            # Route toggle resolution
├── dispatcher.py              # Batch dispatcher
├── mcp_search_driver.py       # MCP search driver
│
├── data/
│   └── sample_jd.txt          # Example JD for testing
│
├── tests/                     # Test suite
├── scripts/                   # One-off run scripts
├── docs/                      # Architecture and iteration history
│   ├── PIPELINE_ITERATION_REPORT.md
│   ├── SYSTEM_HANDOFF.md
│   ├── EMAIL_AUDIT_2026-04-10.md
│   └── plans/
│
├── requirements.txt
├── .env.example
└── .gitignore
```

---

## Ledger semantic index

The email drafter's proof-point selector uses a cached embedding index of
`career_ledger.yaml`. After editing the ledger, rebuild the index:

```
python scripts/build_ledger_index.py
```

This is safe to re-run; it is a no-op if the ledger hash hasn't changed.
Pass `--rebuild` to force re-embedding. Pass `--dry-run` to skip API calls
(writes zero-vector placeholders — useful for CI or testing wiring).

The index lives next to the ledger (path resolved from `CAREER_LEDGER_PATH` /
`CAREER_LEDGER_INDEX_PATH` env vars).

---

## Documentation

- [`docs/PIPELINE_ITERATION_REPORT.md`](docs/PIPELINE_ITERATION_REPORT.md) — Full development history: every problem encountered and how it was solved.
- [`docs/SYSTEM_HANDOFF.md`](docs/SYSTEM_HANDOFF.md) — Architecture notes and known issues.
- [`docs/EMAIL_AUDIT_2026-04-10.md`](docs/EMAIL_AUDIT_2026-04-10.md) — Sample email outputs from a full run.

---

## License

Source-available under the **PolyForm Noncommercial License 1.0.0**. You may read, modify, and use this code for personal, research, or other noncommercial purposes. Commercial use — including productizing, reselling, or building a paid service on top of this codebase — is **not permitted**. See [LICENSE](LICENSE) for full terms.

---

## Disclaimer

This tool generates outreach emails as **drafts** for human review. It does not send anything automatically. You are responsible for reviewing every draft before sending and for complying with anti-spam laws (CAN-SPAM, GDPR, etc.) in your jurisdiction. Use a real personal voice and only contact people you have a legitimate reason to reach.
