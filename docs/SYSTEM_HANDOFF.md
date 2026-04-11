# Networking Automatic Workflow — System Handoff

## Project Location
`/Users/lizhenrong/Downloads/networking_automatic_workflow`

## What This System Does
An automated cold networking pipeline that takes a spreadsheet of job descriptions, discovers relevant contacts at each company, enriches their LinkedIn profiles, generates personalized cold emails, and creates Gmail drafts for human review.

## Input
**Spreadsheet**: `/Users/lizhenrong/Downloads/resume_tailoring_skill/batch_jds.xlsx`
- Column A: Company name (often has scraping errors — may contain ATS platform names like "Careers", "Jobs", "Workforcenow" instead of actual company)
- Column B: Full job description text (always contains the real company name)
- Column C: Job posting URL (ATS links like Ashby, Lever, Greenhouse, or company career pages)
- Column D: Location (optional)

## Pipeline Stages (4 steps per company)

### Stage 1 — JD Parsing (`main.py` → `jd_parser.py`)
- LLM extracts: role_title, company_name, team_name, skills, tech_stack, location, strategic_goal
- Currently **overrides** the LLM-extracted company_name with Column A (`jd_data.company_name = company` at line 184 of `main.py`) — this is a known problem when Column A is wrong

### Stage 2 — Contact Discovery (`main.py` → `discovery_api.py`)
- **5 persona searches run in parallel** via `ThreadPoolExecutor(max_workers=5)`:
  - `[HM]` Hiring Managers — Directors/VPs of the relevant team
  - `[REC]` Recruiters — Technical/talent recruiters at the company
  - `[PEER]` Bridge Contacts — Peers in similar roles
  - `[ALUM]` BC Alumni — Boston College alumni at the company
  - `[IC]` Senior ICs — Senior individual contributors in the role area
- Each persona capped at `PER_PERSONA_TARGET = 4` contacts
- Uses thread-local persona tags (`_thread_ctx.persona_tag`) for readable log prefixes
- Search engines: Tavily (primary), Vertex AI (for small companies), Google CSE (off by default)
- Each candidate goes through LLM verification (`_verify_profile_with_llm()`) to confirm they actually work at the target company
- **Sequential top-up**: If total pool < `DISCOVERY_POOL_TARGET = 20` after dedup, runs additional searches for underrepresented personas
- **Volume balance**: Selects 10 contacts from the pool with balanced persona distribution
- **Name parser validation**: Rejects `@` symbols, title words (director, manager, etc.), >4 word entries in `_clean_name_from_title()`

### Stage 2.5 — LinkedIn Enrichment (`enrichment_router.py` → BrightData)
- Routes (priority order): BrightData REST → BrightData MCP → LinkedIn MCP → Voyager → Paid API → Snippet Only
- Currently only BrightData REST is active (~$0.0015/profile)
- Circuit breakers, daily quotas, rate limiting per route
- **Enrichment filter** (`_apply_enrichment_filter()` in `main.py`):
  - Removes contacts whose enriched company doesn't match the target
  - Removes BC alumni candidates who aren't actually BC alumni
  - Removes contacts with empty company in their profile
- **Backfill loop** (max 2 rounds): When filtering removes contacts, enriches `deficit * 2` replacement contacts from the unselected discovery pool to reduce slow backfill cycles. Max 2 rounds.

### Stage 2.5b — Email Discovery (`discovery_api.py`)
- Per contact: `_find_verified_email(first_name, last_name, company, company_url)`
- **Domain priority** (recently changed): slug-derived domain from URL first, name-derived domain as fallback
- **NLP Email Discovery**: Searches Tavily for `"@{domain}" email format`, LLM extracts the pattern index (first.last, firstlast, etc.)
- **Thread-safe domain lock**: Only one thread per domain runs NLP discovery; others wait and use cache
- **BillionVerify**: SMTP-level email verification (tests if mailbox exists)
- **Pattern cache**: `verified_domain_patterns` dict — once a domain's format is known, all subsequent contacts use it

### Stage 3 — Email Generation (`email_generator.py`)
- Pre-email research via Tavily (company news, recipient details, team context)
- 4 persona-specific email strategies: recruiter, hiring_manager, bridge_contact/bc_alumni, senior_ic
- Achievement matching: `_select_top_achievements()` scores career_ledger.yaml achievements against JD keywords
- Banned phrase list to prevent generic AI language
- `_INVALID_FIRST_NAMES` validation: catches title words in greetings ("Hi Vice" → "Hi There")
- Uses GPT-4o with structured output (`GeneratedEmail` Pydantic model)

### Stage 4 — Gmail Draft Creation (`gmail_scheduler.py`)
- Creates drafts via Gmail API (requires OAuth token in `token.json`)
- 4-second rate limit delay between drafts
- Drafts go to user's Gmail for human review before sending

## Key Files

| File | Purpose |
|------|---------|
| `main.py` | Pipeline orchestration, ATS URL parsing, enrichment filter, backfill loop, parallel discovery |
| `discovery_api.py` | Contact discovery (Tavily/Vertex AI), email permutator, NLP email discovery, LLM verification |
| `enrichment_router.py` | Multi-route LinkedIn enrichment with circuit breakers and quotas |
| `email_generator.py` | Persona-specific email generation with career ledger matching |
| `gmail_auth.py` | Gmail OAuth flow (delete `token.json` to re-auth) |
| `gmail_scheduler.py` | Gmail draft creation |
| `jd_parser.py` | JD text → structured data via LLM |
| `route_config.py` | Toggle routes on/off per stage |
| `career_ledger.yaml` | User's structured achievements for email personalization |
| `user_profile.json` | User's name, email, phone, LinkedIn URL |
| `brightdata_enricher.py` | BrightData REST API enrichment route |

## Improvements Made (April 2026 Session)

### 1. Enrichment Backfill (Feature A)
- **Problem**: Discovering 20-40 contacts but only emailing 3-6 after false positive filtering
- **Fix**: After enrichment filter removes contacts, backfill from unselected discovery pool. Enriches `deficit * 2` contacts per round (2x over-enrichment) to reduce slow backfill cycles. Max 2 rounds.
- **Files**: `main.py` — `_apply_enrichment_filter()`, backfill loop in `process_batch()`

### 2. Parallel Persona Discovery (Feature B)
- **Problem**: 5 persona searches ran sequentially (~4-5 min per JD)
- **Fix**: `ThreadPoolExecutor(max_workers=5)` runs all 5 persona searches simultaneously. Thread-local persona tags (`[HM]`, `[REC]`, `[PEER]`, `[ALUM]`, `[IC]`) for readable logs.
- **Files**: `main.py` — `_discover_with_tag()`, ThreadPoolExecutor block; `discovery_api.py` — `_thread_ctx`, `_log()` wrapper

### 3. Pool Budget Control
- **Problem**: Each persona independently searched for up to 10 contacts (producing 20-50 total, wasting API calls)
- **Fix**: `max_contacts=4` per persona (target ~20 pool). Sequential top-up when pool is short.
- **Files**: `main.py` — `PER_PERSONA_TARGET`, `DISCOVERY_POOL_TARGET`; `discovery_api.py` — `max_contacts` parameter threaded through all methods

### 4. ATS URL Parsing
- **Problem**: `jobs.ashbyhq.com/harperinsure/...` was parsed as `jobs.ashbyhq.com`, causing searches for the wrong company
- **Fix**: `_ATS_DOMAINS` set in `main.py` detects known ATS platforms and extracts company slug from URL path
- **Files**: `main.py` — `_ATS_DOMAINS`, `clean_company_url()`

### 5. Name Parser Validation
- **Problem**: Tavily results like "Operations Coordinator @ Coefficient" parsed as person names
- **Fix**: Reject names containing `@`, title words (director, manager, etc.), or >4 words
- **Files**: `discovery_api.py` — `_TITLE_WORDS`, checks in `_clean_name_from_title()`

### 6. Email Greeting Sanitization
- **Problem**: Emails addressed to "Hi Vice", "Hi Business" when bad names slipped through
- **Fix**: `_INVALID_FIRST_NAMES` frozenset as last-line-of-defense in email generator
- **Files**: `email_generator.py` — `_INVALID_FIRST_NAMES`, sanitization in `_get_strategy_prompt()`

### 7. Email Domain Priority Fix
- **Problem**: Pipeline guessed `harper.com` from company name "Harper", which belongs to HarperCollins. NLP Email Discovery found real HarperCollins email patterns, cached them, and never tried the correct `harperinsure.com`
- **Fix**: Slug-derived domain from URL is now tried first; name-derived domain is fallback
- **Files**: `discovery_api.py` — `_find_verified_email()`, domain ordering logic

### 8. Thread-Safe Email Format Cache
- **Problem**: 5 parallel persona threads all called NLP Email Discovery for the same domain simultaneously (7 calls instead of 1)
- **Fix**: Per-domain `threading.Lock` — first thread discovers, others wait and use cache
- **Files**: `discovery_api.py` — `_domain_locks`, `_domain_locks_guard`, lock block in `_find_verified_email()`

### 9. LinkedIn MCP Route Gating
- **Problem**: MCPEnrichmentRoute tried to spawn `linkedin_mcp_server` subprocess, blocking the pipeline
- **Fix**: Gated behind `is_route_enabled("linkedin_mcp")` check
- **Files**: `enrichment_router.py` — import and conditional check

### 10. Input File Path Change
- **Changed from**: `/Users/lizhenrong/Downloads/networking_automatic_workflow/target_jobs.xlsx`
- **Changed to**: `/Users/lizhenrong/Downloads/resume_tailoring_skill/batch_jds.xlsx`
- **Files**: `main.py` line 459

## Known Issues / Pending Fixes

### CRITICAL: Bad Company Name in Column A
**The #1 issue right now.** 5 of 9 rows in `batch_jds.xlsx` have wrong company names:

| Column A (wrong) | Actual Company | URL |
|-------------------|---------------|-----|
| "Careers" | Adyen | `careers.adyen.com/vacancies/...` |
| "Jobs" | DeVry/unknown | `jobs.dayforcehcm.com/...` |
| "Workforcenow" | Unknown | `workforcenow.adp.com/...` |
| "Pavago" | Pavago (maybe correct) | `jobs.workable.com/view/...` |
| "CareerPlug" | Akiva Technologies | `akiva-technologies-llc.careerplug.com/...` |

**Impact**: Wrong company name → wrong search queries → wrong contacts → wrong email domain → emails bounce. Cascading failure across all stages.

**Proposed fix**: Cross-check Column A against the JD text. The JD parser already extracts a company name from the JD (`jd_data.company_name`), but `main.py:184` overrides it with Column A. Instead: if Column A doesn't appear in the JD text, or matches known ATS/platform names, use the LLM-extracted name. This also requires extracting the correct domain from the URL when Column A is wrong — `_ATS_DOMAINS` needs expansion or a smarter detection approach.

### NLP Discovery Retry Storm
When NLP Email Discovery returns `None` (no email format found for a domain), it doesn't cache the failure. Other threads (or the BillionVerify fallback loop) retry repeatedly. Seen with `intel.wd1.myworkdayjobs.com` (51 calls) and `ryzlinkcorporation.com` (26 calls).

**Fix**: Cache `None` results too, so subsequent lookups skip NLP discovery for domains with no discoverable format.

### ATS Subdomain as Email Domain
URLs like `careers.adyen.com`, `workforcenow.adp.com`, `akiva-technologies-llc.careerplug.com` are not in `_ATS_DOMAINS` (which only lists third-party ATS platforms). They pass through `clean_company_url()` as-is and become the email domain.

**Fix**: Either expand ATS detection, or (better) derive the email domain from the verified company name rather than the URL.

### Duplicate Contacts Across Personas
Same person can appear in multiple persona searches (e.g., "Corey Harper" found as both recruiter and senior_ic). Dedup happens by LinkedIn URL, but if URLs differ slightly or are missing, duplicates slip through.

### Company Page Parsed as Person
"Harper Insurance Group" and "OpenAi Login" were treated as contact names. These are company/bot LinkedIn pages that passed the name parser.

### BillionVerify Reliability
DNS resolution failed for every BillionVerify call during one run (~26 timeout errors, ~4 min wasted). The service itself is up, but any network hiccup causes cascading timeouts. No fast-fail mechanism — if the first call gets a DNS error, the remaining 25 still try and fail individually.

### Enrichment Filter Company Matching
`_company_matches()` does fuzzy matching but can be fooled. "Harper Power, professional law corporation" passed as matching "Harper" (the insurance company). The match logic may need tightening for short/common company names.

## Environment & Auth
- **Python 3.13** with venv at `./venv/`
- **`.env` file** contains: `OPENAI_API_KEY`, `TAVILY_API_KEY`, `BILLIONVERIFY_API_KEY`, `BRIGHTDATA_API_TOKEN`, `GOOGLE_VERTEX_PROJECT_ID`
- **Gmail OAuth**: `credentials.json` (OAuth client) + `token.json` (refresh token, expires periodically — delete and re-run `gmail_auth.py` to re-auth)
- **Route config**: `route_config.yaml` toggles which search/enrichment routes are active

## API Cost Awareness
A single company run uses ~100+ API calls:
- Tavily searches: ~14 per company (paid)
- OpenAI LLM verify: ~36 per company
- NLP Email Discovery: 1 Tavily + 1 OpenAI per domain (after thread-safe fix)
- BrightData enrichment: ~16 per company ($0.0015 each)
- BillionVerify: ~5-26 per company depending on cache hits

## Immediate Next Step
Fix the bad Column A company name issue. The recommended approach: cross-check Column A against the JD text using the LLM-extracted company name, and only use Column A when it's consistent with the JD content.
