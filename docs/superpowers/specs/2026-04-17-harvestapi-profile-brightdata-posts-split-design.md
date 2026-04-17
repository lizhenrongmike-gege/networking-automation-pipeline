# Split enrichment: harvestapi for profile, BrightData for posts

**Date:** 2026-04-17
**Status:** Design approved, awaiting user review before planning.

## Background

BrightData is currently the primary enrichment route. Quality testing on three real LinkedIn profiles (`alexis-caesar`, `tarahabibi`, `andrealanfranconi`) showed `experience: []` and `about` truncated to ~85 characters. A sanity check against Satya Nadella returned full data, ruling out a client bug — the quality gap is BrightData-side for less-prominent profiles.

Apify's harvestapi `linkedin-profile-scraper` returns richer profile data on the same profiles: 321-char `about`, 13 experience entries, full headline, explicit `currentPosition[].companyUniversalName` slug. Its post coverage is weaker than BrightData's activity feed.

BrightData's activity data includes a subtle but solvable limitation: no explicit per-post timestamp, but the LinkedIn snowflake post ID encodes absolute UTC milliseconds in its high 42 bits. Formula: `datetime.fromtimestamp((int(post_id) >> 22) / 1000, tz=timezone.utc)`. This enables "last 30 days" filtering client-side.

## Goal

Use each scraper for what it's best at:

- **harvestapi (Apify)** → profile (name, headline, about, experience, education, current company slug, location)
- **BrightData** → posts/activity only (`recent_activity` string used by the email icebreaker)

Both run for every contact. They are **not fallbacks** for each other. harvestapi is required (profile drives validation); BrightData is optional (missing posts degrades icebreaker but does not drop the contact).

Legacy routes (MCP, Voyager, PaidAPI, BrightData-MCP) remain in the codebase but are disabled by default behind `ENABLE_LEGACY_ROUTES`. They can be re-enabled as a last-resort profile fallback if harvestapi is down.

## Non-goals

- Removing or refactoring the HM discovery phase
- Changing the email generator's two-layer LLM design (separate spec)
- Building the harvestapi posts actor integration (deferred unless BrightData post truncation or missing engagement counts prove to be a blocker after the two-layer icebreaker is live)

## Architecture

```
Contact (from discovery)
   │
   ▼
[1] harvestapi.profile  ── required
   │     ├─ fail  → contact dropped (no enrichment → validation can't run)
   │     └─ ok   → merge profile fields onto contact
   │
   ▼
[2] Validation gates (Layer 2)
   │     A. Company match (exact slug → fuzzy → concurrent-experience)
   │     B. BC alumni (only if persona=bc_alumni)
   │     C. HM verification (only if persona=hiring_manager; demote to senior_ic on fail)
   │     └─ any drop → _filtered_out = True, skip step 3
   │
   ▼
[3] BrightData.posts  ── optional
         ├─ fail  → recent_activity = ""
         └─ ok   → recent_activity populated (last 30 days, originals/own-reshares, ≤500 chars each)
```

Cross-contact parallelism via the existing `ThreadPoolExecutor(max_workers=5)` is unchanged.

## Components

### New

**`apify_enricher.py` — `ApifyProfileRoute`**

- Wraps Apify harvestapi `linkedin-profile-scraper` actor via Apify REST API
- Config: `APIFY_API_TOKEN`, `APIFY_HARVEST_ACTOR_ID`
- Interface: `enrich_one(contact: dict) -> Optional[dict]`
- Returns normalized dict with: `full_name, first_name, last_name, headline, about, current_title, current_company, current_company_slug, location, schools, experience, education, seniority_signals, is_boston_college_alum, experience_summary`
- Owns its own `CircuitBreaker` (threshold 3, reset 300s) and `DailyQuota` (`APIFY_DAILY_LIMIT`, default 500)

### Narrowed

**`brightdata_enricher.py` — `BrightDataEnrichmentRoute`**

- All profile-field extraction removed from `_normalize`. Class becomes posts-only.
- New primary method: `fetch_posts(contact: dict) -> Optional[dict]` returning `{"recent_activity": str, "post_items": list[dict]}`
- Post filter logic (inside a new `_filter_posts` helper):
  - Decode timestamp: `datetime.fromtimestamp((int(post_id) >> 22) / 1000, tz=timezone.utc)`
  - Drop posts older than 30 days
  - Drop entries whose `interaction` contains `"likes"`, `"reacted"`, `"commented on"`, or `"follows"` (keep originals and own-reshares)
  - Cap remaining entries at 8
  - Per-post text cap: 500 chars (vs current 150)
  - Serialize as `" || "`-joined string for `recent_activity` (existing format downstream)
- `post_items` retained as structured list for future two-layer icebreaker LLM
- Circuit breaker/quota kept; daily limit can be raised (narrower call surface)

### New orchestrator

A new method on `EnrichmentRouter`, `_enrich_split(contact)`, replaces `_enrich_with_fallback` as the default path:

```python
def _enrich_split(self, contact: dict) -> tuple[Optional[dict], str]:
    # Step 1: harvestapi profile
    profile = self._apify_route.enrich_one(contact)
    if profile is None:
        return None, "apify_failed"

    # Step 2: merge + gates
    merged = {**profile}
    contact_preview = {**contact, **profile}
    gate_result = self._run_validation_gates(contact_preview)
    if gate_result["dropped"]:
        merged["_filtered_out"] = True
        merged["_filter_reason"] = gate_result["reason"]
        return merged, "apify_only_filtered"
    if gate_result.get("demote_to"):
        merged["persona"] = gate_result["demote_to"]
        merged["_demoted_from"] = contact.get("persona")

    # Step 3: BrightData posts (skip if disabled)
    if os.getenv("ENABLE_POSTS_ENRICHMENT", "true").lower() == "true":
        posts = self._brightdata_route.fetch_posts(contact)
        if posts:
            merged["recent_activity"] = posts.get("recent_activity", "")
            merged["post_items"] = posts.get("post_items", [])
        else:
            merged["recent_activity"] = ""

    return merged, "split"
```

`_run_validation_gates` lives in a new `enrichment_gates.py` module (pure functions, unit-testable).

### Legacy routes (unchanged behavior, disabled by default)

`_auto_configure_routes` wraps MCP / Voyager / PaidAPI / BrightData-MCP construction in:

```python
if os.getenv("ENABLE_LEGACY_ROUTES", "false").lower() == "true":
    # existing route construction
```

These routes only activate if the env var is set. `_enrich_split` does not call them in its default path. A follow-up can add them as a last-resort `apify_failed` fallback if reliability data warrants it.

## Validation gates

### Gate A — Company match

Ordered checks, first match wins:

1. **Exact slug match**: normalized `contact.current_company_slug == target_company_slug`. Normalization: lowercase, strip trailing `-`, strip locale suffixes, strip leading `the-`. Zero-false-negative path.
2. **Fuzzy fallback**: if either slug is missing/empty, fall back to existing `_company_matches(enriched_company, target_company, company_url)`. Preserves current behavior for inputs lacking slugs.
3. **Concurrent-role match**: if (1) and (2) both fail but any entry in `experience[]` has `(end_date is null or empty)` AND that entry's `company_slug` matches target (via step 1 normalization), treat as match. Set `enriched_company` and `enriched_title` to that entry's values so downstream email uses the relevant role.

Drop only if all three fail. Reason logged as `"company_mismatch:<enriched_company>"`.

### Gate B — BC alumni

Only runs for `persona == "bc_alumni"`. Uses harvestapi's `education[].schoolName`. Match rule: any entry's `schoolName` contains `"boston college"` (case-insensitive), **excluding** `"boston college high school"`.

### Gate C — HM seniority verification

Only runs for `persona == "hiring_manager"`. Concatenate `headline + " " + about + " " + experience[0].title` (lowercased), regex-match against:

```
\b(head|vp|vice president|director|manager|lead|chief|founder|co-founder|owner|principal|president|senior director|senior manager)\b
```

- Match → keep `hiring_manager`, populate `seniority_signals` with matched tokens
- No match → set `demote_to = "senior_ic"` (do not drop; contact still emailed as senior_ic)

"Senior" alone is intentionally excluded to avoid false positives ("senior engineer" ≠ HM).

## Contact schema additions

- `current_company_slug: str` — from harvestapi `currentPosition[0].companyUniversalName`. Drives exact match.
- `seniority_signals: list[str]` — matched HM keywords. Empty for non-HM personas or demoted contacts.
- `post_items: list[dict]` — structured post entries from BrightData (retained for future two-layer icebreaker LLM). Fields: `{id, title, link, interaction, ts_iso}`.
- `_demoted_from: Optional[str]` — original persona if Gate C demoted the contact. Useful for telemetry.
- `_filter_reason: Optional[str]` — set when `_filtered_out = True`. Debug/telemetry only.

## Configuration

New env vars:

| Var | Default | Purpose |
|-----|---------|---------|
| `APIFY_API_TOKEN` | — | Required for harvestapi |
| `APIFY_HARVEST_ACTOR_ID` | `harvestapi~linkedin-profile-scraper` | Actor to invoke |
| `APIFY_DAILY_LIMIT` | `500` | Daily quota for harvestapi |
| `ENABLE_POSTS_ENRICHMENT` | `true` | Set to `false` to skip BrightData |
| `ENABLE_LEGACY_ROUTES` | `false` | Set to `true` to re-enable MCP/Voyager/PaidAPI/BD-MCP |

Target company slug resolution: `_extract_company_domain(company_url)` (already exists in `main.py`) produces the slug. Pass it through to `_enrich_split` via the contact dict or as an arg on `enrich_contacts`.

## Error handling

| Scenario | Behavior |
|----------|----------|
| harvestapi HTTP / timeout / 5xx | Route breaker records failure; contact returns `None`; caller sees it as unenriched and drops |
| harvestapi empty payload `[]` | Treated as failure, same as above |
| harvestapi partial payload | Not a failure; use whatever fields exist; gates operate on available fields |
| BrightData HTTP / timeout | `recent_activity = ""`, contact kept, email generator handles empty activity |
| BrightData snapshot returns no activity | Same as above |
| Target company slug missing | Gate A falls back to fuzzy match — no regression |
| harvestapi returns slug `null` | Gate A falls back to fuzzy match |
| Contact matched on concurrent role | `enriched_company` / `enriched_title` set to concurrent entry's values |
| HM contact with no seniority signal | Demoted to `senior_ic`, kept, still gets posts |

## Testing

### Unit

- `ApifyProfileRoute._normalize` on a frozen harvestapi JSON fixture; verify all documented output fields populate
- `BrightDataEnrichmentRoute._filter_posts` on frozen BD activity fixture; verify:
  - Posts older than 30 days dropped
  - Reactions/comments/follows filtered out
  - ≤8 entries retained
  - Each entry ≤500 chars
  - Timestamp decoding matches hand-computed reference values
- `enrichment_gates.gate_company_match`:
  - Exact slug match passes
  - Slug mismatch with fuzzy pass (legacy path)
  - Slug mismatch, fuzzy mismatch, concurrent-experience match passes
  - All three fail → drop
- `enrichment_gates.gate_hm_seniority`:
  - "Director of GTM Ops" → kept, signal `["director"]`
  - "Senior Software Engineer" → demoted (senior alone doesn't count)
  - "VP, Revenue" → kept, signal `["vp"]`
  - "GTM Engineer" → demoted
- `enrichment_gates.gate_bc_alumni`:
  - `"Boston College"` → pass
  - `"Boston College High School"` → fail
  - No education entry → fail

### Integration

End-to-end on three real LinkedIn URLs (`alexis-caesar`, `tarahabibi`, `andrealanfranconi`) at a known target company. Assert:

- All three enriched via `apify` route (not legacy)
- All three have non-empty `about`, `headline`, `current_company_slug`
- BrightData `recent_activity` present on at least one (relaxed assertion — post coverage varies)
- No false negatives on company match (manual spot-check of slug normalization)

### Regression

Existing `tests/test_hm_discovery.py` and related suites must pass unchanged.

## Rollout

Single-step cutover:

1. Land implementation behind all new env vars
2. Set `APIFY_API_TOKEN` in prod, leave `ENABLE_LEGACY_ROUTES=false`
3. Run one small batch, inspect `data/enrichment_fill_log.jsonl` for field fill rates
4. If fill rates on profile fields exceed current BrightData baseline, proceed
5. If harvestapi reliability issues surface later, flip `ENABLE_LEGACY_ROUTES=true` to re-enable fallback

No feature flag on the split itself — the new path is the default path once merged.

## Open questions

None at design time. All decisions made in brainstorming.
