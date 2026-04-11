# Pipeline Optimization: Enrichment Backfill + Parallel Discovery + Pool Budget

**Date:** 2026-03-31
**Status:** Approved
**Scope:** `main.py` + `discovery_api.py`

## Problem

The pipeline discovers 20-40+ contacts per job but selects only 10 for enrichment. After BrightData enrichment, the enrichment filter removes false positives (wrong company, not BC alumni). In the worst case observed (FurtherAI), 7 of 10 were filtered — producing only 3 emails from a pool of 20 discovered contacts. The remaining 10 unselected contacts are never tried.

## Solution

Add a backfill loop after enrichment filtering. When the survivor count drops below `MAX_TOTAL` (10), pull replacement contacts from the unselected discovery pool, enrich only the delta, filter, and repeat up to 2 rounds.

## Design

### Constants

```python
MAX_BACKFILL_ROUNDS = 2   # hard cap to prevent infinite loops
MAX_TOTAL = 10             # existing target count
MAX_PER_PERSONA = 3        # existing per-persona cap
```

### Extract Enrichment Filter Helper

Extract the existing inline filtering block (lines 222-243) into a reusable function:

```python
def _apply_enrichment_filter(contacts, company, company_url):
    """Mark contacts as _filtered_out if they fail company-match or alumni checks.
    Returns the list with _filtered_out flags set (does NOT remove them)."""
    for t in contacts:
        if not t.get("_enriched"):
            continue
        if t.get("persona") == "bc_alumni" and not t.get("is_boston_college_alum"):
            print(f"   [Enrichment Filter] {t.get('name')} is NOT a BC alum (schools: {', '.join(t.get('schools', []))}). Removing.")
            t["_filtered_out"] = True
            continue
        enriched_co = t.get("enriched_company") or ""
        if enriched_co and not _company_matches(enriched_co, company, company_url):
            print(f"   [Enrichment Filter] {t.get('name')} works at '{enriched_co}', not '{company}'. Removing.")
            t["_filtered_out"] = True
    return contacts
```

### Backfill Loop

Inserted after the existing enrichment filter block:

```python
# Snapshot tried URLs (selected + filtered-out)
tried_urls = {t.get('linkedin_url', '') for t in all_targets}
tried_urls |= {t.get('linkedin_url', '') for t in contacts_before_filter if t.get('_filtered_out')}

for backfill_round in range(MAX_BACKFILL_ROUNDS):
    deficit = MAX_TOTAL - len(all_targets)
    if deficit <= 0:
        break

    # Count survivors per persona
    survivor_counts = {}
    for t in all_targets:
        p = t.get('persona', 'senior_ic')
        survivor_counts[p] = survivor_counts.get(p, 0) + 1

    # Pick replacements: round-robin from under-represented personas (alumni last)
    # Over-enrich at 2x deficit to reduce backfill rounds (BrightData is cheap, round-trips are not)
    enrich_target = deficit * 2
    replacements = []
    persona_order = ['hiring_manager', 'recruiter', 'bridge_contact', 'senior_ic', 'bc_alumni']
    for persona in persona_order:
        if len(replacements) >= enrich_target:
            break
        current_count = survivor_counts.get(persona, 0)
        available = [c for c in persona_pools[persona]
                     if c.get('linkedin_url', '') not in tried_urls]
        take = min(MAX_PER_PERSONA - current_count, len(available), enrich_target - len(replacements))
        if take > 0:
            replacements.extend(available[:take])
            tried_urls.update(c.get('linkedin_url', '') for c in available[:take])

    if not replacements:
        print(f"   [Backfill] No more untried contacts in pool. Stopping.")
        break

    print(f"\n   [Backfill Round {backfill_round+1}] Enriching {len(replacements)} replacement contacts...")
    replacements = enricher.enrich_contacts(replacements)

    _apply_enrichment_filter(replacements, company, company_url)
    before = len(replacements)
    replacements = [t for t in replacements if not t.get('_filtered_out')]
    filtered = before - len(replacements)

    if filtered:
        print(f"   [Enrichment Filter] Removed {filtered} false positives in backfill round {backfill_round+1}.")

    all_targets.extend(replacements)
    print(f"   [Backfill Round {backfill_round+1}] +{len(replacements)} survived. Total: {len(all_targets)}/{MAX_TOTAL}")
```

### Replacement Selection Priority

1. Count how many survivors each persona already has
2. Round-robin through personas with `survivors < MAX_PER_PERSONA` AND untried contacts in pool
3. Persona order: `hiring_manager → recruiter → bridge_contact → senior_ic → bc_alumni` (alumni last because they have the highest false positive rate from the BC education check)
4. Pick up to `deficit` contacts total

### Constraints

- **No new discovery API calls** — only uses already-discovered contacts in `persona_pools`
- **Enriches only the exact deficit** — if 7 filtered, enrich at most 7 replacements
- **MAX_BACKFILL_ROUNDS = 2** — hard stop even if pool has more contacts
- **Respects MAX_PER_PERSONA = 3** across all rounds combined (not per round)
- **Same enricher instance** — BrightData connection/auth is warm, circuit breaker state carries over

### Required Code Changes

1. **Before existing filter block**: snapshot `contacts_before_filter = list(all_targets)` (1 line)
2. **Extract**: move existing inline filter to `_apply_enrichment_filter()` helper function
3. **Replace**: existing inline filter with call to `_apply_enrichment_filter(all_targets, company, company_url)`
4. **Add**: backfill loop after the filter block (~35 lines)

### Files Changed

- `main.py` — backfill loop, parallel discovery, top-up pass
- `discovery_api.py` — `_log()` wrapper, `max_contacts` parameter, `print` → `_log` replacement

### Files NOT Changed

- `enrichment_router.py`
- `brightdata_enricher.py`
- `pre_email_research.py`
- `email_generator.py`

---

## Feature B: Parallel Persona Discovery with Pool Budget

### Problem

5 persona searches run sequentially (~60-90s). Each independently finds up to 10 contacts, producing pools of 20-50 — far more than the 10 selected for enrichment. Wastes both time and API calls.

### Solution

1. Run all 5 persona searches in parallel via `ThreadPoolExecutor` (~15-20s instead of ~60-90s)
2. Cap each persona at 4 contacts (`max_contacts=4`, total target ~20)
3. After parallel discovery, if total < 20, do a sequential top-up from personas that hit their cap

### Constants

```python
DISCOVERY_POOL_TARGET = 20
PER_PERSONA_TARGET = 4     # 5 × 4 = 20
```

### Thread-Local Persona Prefix (`discovery_api.py`)

Add a thread-safe logging wrapper so parallel output is distinguishable:

```python
import threading

_thread_ctx = threading.local()

def _log(msg):
    """Thread-safe logger that prepends persona prefix when running in parallel."""
    prefix = getattr(_thread_ctx, 'persona_tag', '')
    if prefix:
        stripped = msg.lstrip()
        indent = msg[:len(msg) - len(stripped)]
        print(f"{indent}[{prefix}] {stripped}")
    else:
        print(msg)
```

Replace all ~40 `print(f"...")` calls in discovery methods with `_log(f"...")`. Mechanical find-and-replace, no logic changes.

When running single-threaded (no tag set), `_log()` falls back to plain `print()` — zero behavior change.

### `max_contacts` Parameter (`discovery_api.py`)

Add `max_contacts: int = 10` to:
- `_search_tavily()` — replace `if len(results) >= 10` with `if len(results) >= max_contacts`
- `_search_vertex_ai()` — same pattern
- `_search_google_cse()` — same pattern
- `_discover_employees()` — pass through to search methods
- `find_hiring_manager()`, `find_senior_ic()`, `find_recruiter()`, `find_bridge_contacts()`, `find_alumni()` — pass through

This means fewer search rounds fire: if round 1 finds 4 contacts, rounds 2/3 are skipped entirely. Direct Tavily/Vertex API call savings.

### Parallel Discovery (`main.py`)

```python
from concurrent.futures import ThreadPoolExecutor
import threading

# Import _thread_ctx from discovery_api for persona tagging
from discovery_api import _thread_ctx

def _discover_with_tag(tag, fn, *args, **kwargs):
    """Set thread-local persona tag before calling discovery."""
    _thread_ctx.persona_tag = tag
    try:
        return fn(*args, **kwargs)
    finally:
        _thread_ctx.persona_tag = ''

# Run all 5 persona searches in parallel
with ThreadPoolExecutor(max_workers=5) as pool:
    f_mgr = pool.submit(_discover_with_tag, "HM",
        discoverer.find_hiring_manager, company, team, domain_kw,
        prefer_linkedin=prefer_li, location=loc, is_remote=remote,
        company_url=company_url, max_contacts=PER_PERSONA_TARGET)
    f_ic  = pool.submit(_discover_with_tag, "IC",
        discoverer.find_senior_ic, company, role, domain_kw,
        prefer_linkedin=prefer_li, location=loc, is_remote=remote,
        company_url=company_url, max_contacts=PER_PERSONA_TARGET)
    f_rec = pool.submit(_discover_with_tag, "REC",
        discoverer.find_recruiter, company, team, domain_kw,
        prefer_linkedin=prefer_li, location=loc, is_remote=remote,
        company_url=company_url, max_contacts=PER_PERSONA_TARGET)
    f_br  = pool.submit(_discover_with_tag, "PEER",
        discoverer.find_bridge_contacts, company, team, role, domain_kw,
        prefer_linkedin=prefer_li, location=loc, is_remote=remote,
        company_url=company_url, max_contacts=PER_PERSONA_TARGET)
    f_al  = pool.submit(_discover_with_tag, "ALUM",
        discoverer.find_alumni, company, domain_kw,
        prefer_linkedin=prefer_li, location=loc, is_remote=remote,
        company_url=company_url, max_contacts=PER_PERSONA_TARGET)

managers = f_mgr.result()
peers = f_ic.result()
recruiters = f_rec.result()
bridge_contacts = f_br.result()
alumni = f_al.result()
```

### Sequential Top-Up Pass (`main.py`)

After parallel discovery and dedup into `persona_pools`:

```python
total_unique = sum(len(v) for v in persona_pools.values())

if total_unique < DISCOVERY_POOL_TARGET:
    shortfall = DISCOVERY_POOL_TARGET - total_unique
    # Personas that hit their cap likely have more available
    expandable_order = ['hiring_manager', 'recruiter', 'bridge_contact', 'senior_ic']
    
    for persona in expandable_order:
        if shortfall <= 0:
            break
        if len(persona_pools[persona]) < PER_PERSONA_TARGET:
            continue  # this persona was already sparse, skip
        
        # Re-run search for this persona with a small bonus
        bonus = min(shortfall, 3)  # at most 3 extra per persona
        _thread_ctx.persona_tag = f"TOP-UP"
        # Map persona to discovery function
        find_fn = {
            'hiring_manager': discoverer.find_hiring_manager,
            'recruiter': discoverer.find_recruiter,
            'bridge_contact': discoverer.find_bridge_contacts,
            'senior_ic': discoverer.find_senior_ic,
        }[persona]
        extra = find_fn(company, ..., max_contacts=PER_PERSONA_TARGET + bonus)
        _thread_ctx.persona_tag = ''
        
        # Add only new contacts not already in pool
        new_count = 0
        for c in extra:
            url = c.get('linkedin_url', '')
            if url and url not in seen_urls:
                c['persona'] = persona
                persona_pools[persona].append(c)
                seen_urls.add(url)
                new_count += 1
                shortfall -= 1
                if shortfall <= 0:
                    break
        
        if new_count:
            print(f"   [Top-Up] Added {new_count} extra {persona} contacts.")
```

**Note**: The top-up re-runs the same discovery function but with a higher `max_contacts`. Since search round 1 is cached by the Tavily/Vertex APIs (same query), it will mostly return the same contacts (filtered by `seen_urls`) plus new ones from round 2/3 that were previously skipped due to the cap. This costs 1 additional API call per top-up persona.

### Expected Timing Impact

| Phase | Before | After |
|-------|--------|-------|
| 5 persona searches | ~60-90s (sequential) | ~15-20s (parallel) |
| API calls per persona | 2-3 rounds × 10 results | 1-2 rounds × 4 results |
| Total discovery API calls | ~22 (9 Vertex + 13 Tavily) | ~10-14 (early-stop at 4) |
| Pool size | 20-50 contacts | ~20 contacts (controlled) |
| Top-up (when needed) | N/A | ~5-10s, 1-2 extra API calls |

---

## Combined Expected Impact (A + B)

**Per-JD timing estimate:**

| Phase | Before | After |
|-------|--------|-------|
| Discovery | ~60-90s | ~15-20s (parallel + cap) |
| Enrichment (initial 10) | ~30-50s | ~30-50s (unchanged) |
| Enrichment filter | instant | instant |
| Backfill (if needed) | N/A | ~10-20s (2x deficit, 1 round usually) |
| Pre-email research | ~30-40s | ~30-40s (unchanged) |
| Email gen + sleeps | ~90s | ~90s (unchanged) |
| **Total** | **~4-5 min** | **~3-4 min** |

**Per-JD output:**
- Before: 3-6 emails (false positives wasted)
- After: 8-10 emails (backfill from controlled pool)

**Per-JD API costs:**
- Discovery calls: reduced ~40% (fewer search rounds due to cap)
- BrightData calls: +4-8 more (backfill), ~$0.01
- Net: slightly more BrightData, significantly fewer Tavily/Vertex
