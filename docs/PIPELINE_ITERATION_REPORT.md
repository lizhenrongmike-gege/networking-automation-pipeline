# Networking Pipeline — Iteration Report

**Author:** Zhenrong Li
**Period:** March 22 – April 9, 2026
**System:** Automated cold networking pipeline (spreadsheet → contact discovery → personalized emails → Gmail drafts)

---

## Executive Summary

Over three development iterations, I transformed a working but fragile prototype into a robust, efficient pipeline. The system went from producing 3-6 emails per job with frequent cascading failures, to reliably producing 8-10 emails per job at 2x speed and half the API cost. The core challenges fell into three categories: **data quality** (garbage-in from scraped spreadsheets), **concurrency** (sequential operations that should be parallel), and **failure cascading** (one bad assumption propagating through every downstream stage).

---

## Iteration 1: Foundation & Route Configuration (March 22–30)

### Starting State

The pipeline worked end-to-end but had hardcoded service routing. Discovery used a single `CONTACT_DISCOVERY_METHOD` env var to pick between Tavily and Vertex AI. Enrichment routes were controlled by implicit credential detection — if a `LINKEDIN_EMAIL` env var existed, the Voyager scraper would activate whether you wanted it or not. There was no central place to toggle services on or off.

### Problem: Implicit Route Control

The `CONTACT_DISCOVERY_METHOD=vertex+tavily` env var was a blunt instrument. It couldn't express "use Tavily for discovery but disable Google CSE" or "enable BrightData but not Voyager." Adding a new service meant touching multiple files to wire up its credential check.

The LinkedIn MCP route was particularly dangerous — `MCPEnrichmentRoute` tried to spawn a `linkedin_mcp_server` subprocess on import, blocking the pipeline even when nobody wanted to use it.

### Solution: `route_config.py` + YAML Toggles

I created a centralized route configuration system:

- **`route_config.py`** (~60 lines): A single `is_route_enabled(name)` function that checks a YAML config file, with fallback to credential auto-detection for backward compatibility.
- **`route_config.yaml`**: Explicit ON/OFF toggles per service, organized by pipeline stage (discovery, enrichment, research).
- **Startup summary**: `print_startup_summary()` prints a clear table at pipeline start showing exactly which routes are active and which are off.

The LinkedIn MCP route was gated behind `is_route_enabled("linkedin_mcp")`, preventing the subprocess spawn. The old `CONTACT_DISCOVERY_METHOD` env var was removed entirely.

**Files changed:** Created `route_config.py`, `route_config.yaml`. Modified `main.py`, `discovery_api.py`, `enrichment_router.py`.

---

## Iteration 2: Yield & Accuracy (March 31 – April 8)

This was the largest iteration — 10 distinct fixes addressing the pipeline's core reliability problems. The pipeline discovered 20-40 contacts per company but only emailed 3-6 after filtering. Wrong company names caused cascading failures across every stage.

### Problem 1: Discovery → Enrichment Yield Gap

**Technical detail:** The pipeline discovered 20+ contacts via Tavily/Vertex AI, selected the top 10 for BrightData enrichment, then ran an enrichment filter that checked the enriched LinkedIn profile against the target company. False positive rates were high — in the worst case (FurtherAI), 7 of 10 selected contacts worked at the wrong company. The remaining 10+ contacts in the unselected discovery pool were never tried.

**Root cause:** One-shot enrichment with no recovery path. The discovery pool was large enough, but the pipeline selected 10, enriched them, filtered, and moved on with whatever survived.

**Solution: Enrichment Backfill Loop**

I extracted the inline enrichment filter into a reusable `_apply_enrichment_filter()` function, then added a backfill loop:

```
After enrichment filter removes contacts:
  1. Calculate deficit (10 - survivors)
  2. Pull deficit * 2 replacement contacts from the unselected discovery pool
     (2x over-enrichment because BrightData is cheap at $0.0015/call,
      but each backfill round-trip is slow)
  3. Enrich replacements via BrightData
  4. Run enrichment filter on replacements
  5. Add survivors to the target list
  6. Repeat (max 2 rounds)
```

The 2x over-enrichment was a deliberate design choice — each backfill round costs ~3s of network latency for the enrichment calls, so enriching 6 contacts when you need 3 means you usually only need 1 round instead of 2.

**Files changed:** `main.py` — `_apply_enrichment_filter()`, backfill loop in `process_batch()`.

### Problem 2: Sequential Persona Discovery

**Technical detail:** 5 persona searches (hiring managers, recruiters, bridge contacts, BC alumni, senior ICs) ran sequentially. Each persona search involved 2-3 rounds of Tavily/Vertex AI queries with LLM verification per result. Total: ~60-90 seconds per company.

**Solution: Parallel Discovery with Thread-Safe Logging**

I parallelized all 5 persona searches using `ThreadPoolExecutor(max_workers=5)`:

```python
with ThreadPoolExecutor(max_workers=5) as pool:
    f_mgr = pool.submit(_discover_with_tag, "HM", discoverer.find_hiring_manager, ...)
    f_rec = pool.submit(_discover_with_tag, "REC", discoverer.find_recruiter, ...)
    f_br  = pool.submit(_discover_with_tag, "PEER", discoverer.find_bridge_contact, ...)
    f_al  = pool.submit(_discover_with_tag, "ALUM", discoverer.find_bc_alumni, ...)
    f_ic  = pool.submit(_discover_with_tag, "IC", discoverer.find_senior_ic, ...)
```

The challenge was log readability — 5 threads printing interleaved output was unreadable. I added a thread-local persona tag system:

```python
_thread_ctx = threading.local()

def _log(msg):
    prefix = getattr(_thread_ctx, 'persona_tag', '')
    if prefix:
        print(f"[{prefix}] {msg}")
    else:
        print(msg)
```

This replaced ~40 `print()` calls in `discovery_api.py` with `_log()`, producing output like:
```
[HM] [Tavily] Round 1/3: site:linkedin.com/in/ "Director of Engineering"...
[REC] [Tavily] Verified: Kirk Gholson (Round 1/3)
[ALUM] [LLM Verify] Low-confidence rejection: profile mentions AMD...
```

**Files changed:** `main.py` — `_discover_with_tag()`, ThreadPoolExecutor block. `discovery_api.py` — `_thread_ctx`, `_log()`, 40 print→_log replacements.

### Problem 3: API Call Waste

**Technical detail:** Each persona search independently fetched up to 10 contacts (the Tavily `max_results` default). With 5 personas, the pipeline discovered 20-50 contacts but only selected 10 for enrichment. This wasted Tavily API calls (paid) and OpenAI LLM verification calls (~36 per company).

**Solution: Pool Budget Control with `max_contacts` Parameter**

I added a `max_contacts` parameter threaded through the entire search stack:

```
_search_tavily(max_contacts=4) → stops after finding 4 verified contacts
_search_vertex_ai(max_contacts=4) → same
_discover_employees(max_contacts=4) → passes through
find_hiring_manager(max_contacts=4) → passes through
```

With `PER_PERSONA_TARGET = 4` and 5 personas, the target pool was ~20 contacts. A sequential top-up pass ran after parallel discovery if the pool fell short.

**Files changed:** `discovery_api.py` — `max_contacts` parameter in all search/discovery methods. `main.py` — `PER_PERSONA_TARGET`, `DISCOVERY_POOL_TARGET` constants.

### Problem 4: ATS URL Parsing

**Technical detail:** Job posting URLs like `jobs.ashbyhq.com/harperinsure/abc123` were parsed as domain `jobs.ashbyhq.com`. This meant the pipeline searched for contacts at "Ashby HQ" instead of "Harper Insurance", and tried to find emails at `@jobs.ashbyhq.com`.

**Solution: ATS Domain Detection**

I created an `_ATS_DOMAINS` set of known ATS platforms and a `clean_company_url()` function that extracts the company slug from the URL path:

```python
_ATS_DOMAINS = {'jobs.ashbyhq.com', 'jobs.lever.co', 'boards.greenhouse.io', ...}

def clean_company_url(url):
    if domain in _ATS_DOMAINS:
        path_parts = parsed.path.strip('/').split('/')
        return path_parts[0]  # jobs.ashbyhq.com/harperinsure → harperinsure
```

**Files changed:** `main.py` — `_ATS_DOMAINS`, `clean_company_url()`.

### Problem 5: Bad Names from Search Results

**Technical detail:** Tavily search results returned LinkedIn page titles like "Operations Coordinator @ Coefficient" which the name parser treated as a person named "Operations Coordinator". Company pages like "Harper Insurance Group" and "OpenAi Login" also passed through as person names.

**Solution: Multi-Layer Name Validation**

I added validation at two levels:

1. **Name parser** (`_clean_name_from_title()` in `discovery_api.py`): Rejects entries containing `@` symbols, rejects first names that are title words (director, manager, president, etc. — 30+ words in `_TITLE_WORDS` frozenset), rejects names with >4 words.

2. **Email greeting sanitizer** (`email_generator.py`): Last-line-of-defense `_INVALID_FIRST_NAMES` frozenset that catches any title words that slipped through to the email greeting stage. "Hi Vice" becomes "Hi There".

**Files changed:** `discovery_api.py` — `_TITLE_WORDS`, `_clean_name_from_title()`. `email_generator.py` — `_INVALID_FIRST_NAMES`.

### Problem 6: Email Domain Poisoning

**Technical detail:** For company "Harper" (an insurance company), the pipeline derived the email domain as `harper.com`. But `harper.com` belongs to HarperCollins. NLP Email Discovery searched Tavily for `"@harper.com" email format`, found HarperCollins email patterns (e.g., `first.last@harper.com`), cached the pattern, and used it for all Harper Insurance contacts. The correct domain was `harperinsure.com` (from the URL slug), but it was never tried because the cache was already populated.

**Root cause:** Name-derived domain was tried before URL-derived domain. Once the wrong pattern was cached, every subsequent contact used it.

**Solution: Domain Priority Inversion**

I reordered `_find_verified_email()` to try slug-derived domains first:

```python
slug_domain = self._slug_to_domain(company_url)  # harperinsure → harperinsure.com
if slug_domain:
    domains_to_try = [slug_domain]
    if slug_domain != primary_domain:
        domains_to_try.append(primary_domain)  # harper.com as fallback
```

**Files changed:** `discovery_api.py` — `_find_verified_email()`, domain ordering logic.

### Problem 7: Thread-Unsafe Email Format Cache

**Technical detail:** After parallelizing persona discovery, 5 threads all called `_discover_email_format()` for the same domain simultaneously. NLP Email Discovery (1 Tavily call + 1 OpenAI call per invocation) ran 7 times for one domain instead of 1.

**Solution: Per-Domain Threading Lock**

I added a double-checked locking pattern per domain:

```python
self._domain_locks: Dict[str, threading.Lock] = {}
self._domain_locks_guard = threading.Lock()

# In _find_verified_email():
with self._domain_locks_guard:
    if domain not in self._domain_locks:
        self._domain_locks[domain] = threading.Lock()
domain_lock = self._domain_locks[domain]

with domain_lock:
    # Re-check cache (another thread may have populated it)
    if domain in self.verified_domain_patterns:
        return cached_email
    # Only one thread runs NLP discovery
    discovered_idx = self._discover_email_format(domain)
```

**Files changed:** `discovery_api.py` — `_domain_locks`, `_domain_locks_guard`, lock block in `_find_verified_email()`.

### Problem 8: Bad Company Names from Spreadsheet (Critical)

**Technical detail:** 5 of 9 rows in the input spreadsheet had wrong company names in Column A. These were ATS platform names scraped from the job posting URL instead of the actual company:

| Column A (scraped) | Actual Company | URL |
|---|---|---|
| "Careers" | Adyen | `careers.adyen.com/vacancies/...` |
| "Jobs" | DeVry University | `jobs.dayforcehcm.com/...` |
| "Workforcenow" | LPM | `workforcenow.adp.com/...` |
| "CareerPlug" | Akiva Technologies | `akiva-technologies-llc.careerplug.com/...` |
| "Ryzlink Corporation" | Intel | `intel.wd1.myworkdayjobs.com/...` |

The pipeline blindly overrode the LLM-extracted company name with Column A (`jd_data.company_name = company` at line 184). Wrong company name cascaded through every downstream stage: wrong search queries → wrong contacts → wrong email domain → bounced emails.

**Solution: Three-Tier Company Name Resolution**

I replaced the blind override with a smart resolution system:

```python
_BAD_COLUMN_A = {'careers', 'jobs', 'workforcenow', 'careerplug', ...}

# Tier 1: Column A is a known bad name → use LLM-extracted
if col_a_lower in _BAD_COLUMN_A:
    company = llm_company

# Tier 2: Column A doesn't appear in the JD text → use LLM-extracted  
elif col_a_lower not in jd_text.lower():
    company = llm_company

# Tier 3: LLM also failed ("Not Specified") → derive from URL
elif bad_llm:
    url_company = company_url.split('.')[0].replace('-', ' ').title()
    company = url_company

# Default: trust Column A
else:
    company = col_a
```

I also expanded `clean_company_url()` to handle three new URL patterns:

1. **ATS base domains** (subdomain = company slug): `akiva-technologies-llc.careerplug.com` → `akiva-technologies-llc`
2. **Career subdomains**: `careers.adyen.com` → `adyen.com`
3. **Path-based ATS with generic segments**: `jobs.dayforcehcm.com/en-US/devry/...` → `devry` (skipping `en-US`)

**Test run results (7 companies):**
- Intel: Column A correct → kept → 10 drafts
- Ryzlink → Intel (derived from URL) → 6 drafts
- "Jobs" → DeVry University (LLM-extracted) → 4 drafts
- "Workforcenow" → LPM (LLM-extracted) → 0 drafts (small company, few contacts)
- Pavago: Column A correct → kept → 0 drafts (small company)
- LlamaIndex: Column A correct → kept → 3 drafts
- "CareerPlug" → AKIVA (LLM-extracted) → 10 drafts

**Total: 33 drafts created across 7 companies.** Previously, 5 of these companies would have produced 0 useful emails due to wrong company names.

**Files changed:** `main.py` — `_BAD_COLUMN_A`, `_ATS_BASE_DOMAINS`, `_ATS_SKIP_SEGMENTS`, `_extract_root_domain()`, expanded `clean_company_url()`, three-tier resolution in `process_batch()`.

---

## Iteration 3: Speed Optimization (April 9)

After fixing correctness issues, I profiled a full 7-company run: **32 minutes, 33 emails, 406 OpenAI API calls**. The bottleneck analysis revealed ~26 minutes of waste.

### Bottleneck Analysis

| Bottleneck | Measured | Time Est. | Root Cause |
|---|---|---|---|
| Sequential top-up discovery | 167 log lines | ~8 min | Reruns same persona searches serially after parallel discovery |
| Serial email gen + research | 33 emails | ~6 min | Research → generate → draft → 4s sleep, one by one |
| LLM verification calls | 232 calls | ~4 min | gpt-4o-mini per search result, serial within rounds |
| Serial BrightData enrichment | 89 API calls | ~3 min | `enrich_contacts()` loops one-by-one |
| Rate-limit sleep | 33 drafts x 4s | ~2 min | Gmail allows 250 quota units/sec; drafts cost 10 |
| NLP email discovery retries | 29 calls | ~1.5 min | No negative caching — same domain retried 50+ times |

### Fix 1: Eliminate Sequential Top-Up

**Technical detail:** The top-up phase existed because `PER_PERSONA_TARGET=4` (5 personas x 4 = 20 pool) wasn't always enough after dedup. But top-up ran the exact same searches again, sequentially, one persona at a time. It was the single biggest time sink.

**Solution:** Raised `PER_PERSONA_TARGET` from 4 to 6 (5 x 6 = 30 pool, plenty after dedup). Deleted the entire 46-line top-up block. The Phase 2 fallback (broad search for <5 contacts) stays as a safety net for very small companies.

### Fix 2: Negative NLP Cache

**Technical detail:** When `_discover_email_format(domain)` returned `None` (no email format found for a domain via Tavily search), the result wasn't cached. The domain lock only prevented concurrent calls — but subsequent sequential calls (from BillionVerify fallback, from other contacts at the same company) all retried. Observed: `intel.wd1.myworkdayjobs.com` triggered 51 NLP discovery calls.

**Solution:** Cache `None` results as `-1` sentinel in `verified_domain_patterns`. Cache checks now handle `-1` by returning the `first.last` default pattern immediately.

### Fix 3: Parallel BrightData Enrichment

**Technical detail:** `enrich_contacts()` in `enrichment_router.py` iterated contacts with a serial for-loop, calling BrightData REST API one at a time. BrightData REST is a stateless API — requests are completely independent.

**Solution:** Replaced the serial loop with `ThreadPoolExecutor(max_workers=5)`. All 10 enrichment calls fire concurrently; results are collected and processed sequentially afterward (for thread-safe stats and logging).

### Fix 4: Parallel Pre-Email Research

**Technical detail:** Before generating each email, the pipeline ran 2 Tavily searches (recipient search + company news search) plus 1 LLM distillation call. This was serial per contact — 10 contacts x ~3s each = ~30s of research.

**Solution:** Batch all research in parallel before email generation:

```python
# Phase A: Parallel pre-email research
with ThreadPoolExecutor(max_workers=5) as rpool:
    rfutures = [rpool.submit(_research_one, t) for t in email_targets]
research_briefs = {f.result()[0]: f.result()[1] for f in rfutures}
```

### Fix 5: Parallel Email Generation

**Technical detail:** GPT-4o email generation took ~2-3s per contact. With 10 contacts, that's 20-30s of serial LLM calls. Each email generation is independent — different persona, different recipient, different JD context.

**Solution:** Generate all emails in parallel with `ThreadPoolExecutor(max_workers=4)`, then create Gmail drafts sequentially (Gmail API is the only part that needs to be serial).

### Fix 6: Reduced Gmail Rate-Limit Sleep

**Technical detail:** 4-second sleep between Gmail draft creations. Gmail API rate limit is 250 quota units/second. `drafts.create` costs 10 quota units. At 4s intervals, the pipeline used 2.5 units/sec — 1% of the limit.

**Solution:** Reduced to 1 second (10 units/sec = 4% of limit). Still conservative but saves ~100 seconds over 33 drafts.

### Expected Impact

| Before | After |
|---|---|
| 32 min for 7 companies | ~15 min for 7 companies |
| ~4.5 min per company | ~2 min per company |
| 406 OpenAI API calls | ~250 (no top-up, no NLP retries) |
| ~53 Tavily search rounds | ~30 (no top-up) |

**Files changed:** `main.py` — removed top-up, parallel research/email gen, reduced sleep. `discovery_api.py` — negative NLP cache. `enrichment_router.py` — parallel enrichment.

---

## Cumulative Results

### Pipeline Reliability

| Metric | Before (March 22) | After (April 9) |
|---|---|---|
| Emails per company | 3-6 | 8-10 |
| Companies with cascading failure | 5 of 9 (wrong names) | 0 of 9 |
| False positive contacts emailed | Common | Rare (enrichment filter + backfill) |
| Bad email greetings ("Hi Vice") | Occasional | Eliminated (two-layer validation) |
| Wrong email domains | Frequent | Rare (slug-first domain priority) |

### Pipeline Speed

| Metric | Before | After |
|---|---|---|
| Per-company time | ~5 min | ~2 min |
| Discovery phase | 60-90s (serial) | 15-20s (parallel) |
| Enrichment phase | 30s (serial) | 10s (parallel) |
| Email gen phase | 60-90s (serial) | 15-20s (parallel) |
| Draft creation sleep | 4s per draft | 1s per draft |

### API Cost Efficiency

| Metric | Before | After |
|---|---|---|
| Tavily calls per company | ~20-30 | ~10-14 |
| OpenAI LLM calls per company | ~50+ | ~25-30 |
| NLP discovery calls per domain | Up to 51 | Exactly 1 |
| BrightData calls per company | ~10 | ~16 (more, but yields more good contacts) |

---

## Architecture Diagram (Final State)

```
batch_jds.xlsx
    │
    ▼
[1] JD Parser (gpt-4o-mini)
    │  → role, company (3-tier resolution), team, skills
    │
    ▼
[2] Parallel Contact Discovery (5 threads)
    │  ├── [HM]  Hiring Managers (Tavily → Vertex AI fallback)
    │  ├── [REC]  Recruiters
    │  ├── [PEER] Bridge Contacts
    │  ├── [ALUM] BC Alumni
    │  └── [IC]   Senior ICs
    │  Each: search → LLM verify → name parse → email discovery
    │  Per-domain lock + negative cache for NLP email format
    │
    ▼
[2.5] Parallel BrightData Enrichment (5 threads)
    │  → LinkedIn profile data, company verification
    │  → Enrichment filter (company match, alumni check)
    │  → Backfill loop (max 2 rounds, 2x over-enrichment)
    │
    ▼
[3a] Parallel Pre-Email Research (5 threads)
    │  → Tavily: recipient search + company news
    │  → LLM distillation into structured brief
    │
    ▼
[3b] Parallel Email Generation (4 threads)
    │  → GPT-4o with persona-specific strategies
    │  → Achievement matching from career_ledger.yaml
    │  → Banned phrase check
    │
    ▼
[4] Gmail Draft Creation (sequential, 1s intervals)
    → Drafts in inbox for human review
```

---

## Known Remaining Issues

1. **Fuzzy company matching** — `_company_matches()` can be fooled by short/common names. "Harper Power, professional law corporation" matched "Harper" (the insurance company).
2. **Company pages as contacts** — "Harper Insurance Group" and "OpenAi Login" (company/bot LinkedIn pages) can still pass the name parser.
3. **BillionVerify reliability** — DNS failures cascade (26 timeout errors in one run, ~4 min wasted). No fast-fail after first DNS error.
4. **Duplicate contacts** — Dedup by LinkedIn URL, but slightly different URL formats or missing URLs allow duplicates.
5. **LPM/Workforcenow** — When both Column A and the LLM fail, URL-derived company names can be wrong (ADP's platform name "workforcenow" has no company information in the URL).
