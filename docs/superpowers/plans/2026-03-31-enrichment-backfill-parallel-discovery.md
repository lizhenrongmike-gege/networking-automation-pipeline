# Enrichment Backfill + Parallel Discovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Maximize email output per JD by backfilling contacts after enrichment filtering, and cut discovery time ~4x via parallel persona searches with a controlled pool budget of ~20.

**Architecture:** Two features in two files. Feature A adds a backfill loop in `main.py` that pulls replacement contacts from the unselected discovery pool when enrichment filtering removes false positives. Feature B parallelizes 5 persona searches via `ThreadPoolExecutor`, adds thread-local log prefixes in `discovery_api.py`, and caps per-persona results at 4 with a sequential top-up when the pool is short.

**Tech Stack:** Python 3.13, `concurrent.futures.ThreadPoolExecutor`, `threading.local()`

---

### Task 1: Add `_log()` thread-safe logger to `discovery_api.py`

**Files:**
- Modify: `discovery_api.py:1-15` (imports section)

- [ ] **Step 1: Add threading import and `_log()` function**

Add these lines near the top of `discovery_api.py`, after the existing imports (around line 15):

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

- [ ] **Step 2: Replace all `print(f"...` calls in discovery methods with `_log(f"...`**

This is a mechanical find-and-replace. Replace every `print(f"` with `_log(f"` in the following methods ONLY (do NOT touch `__init__` or other non-discovery methods):
- `_find_verified_email()` (~6 print calls around lines 113, 174, 216, 223, 228, 231, 236, 241, 246, 251)
- `_llm_verify_candidate()` (~2 print calls around lines 312, 315)
- `_search_tavily()` (~7 print calls around lines 363, 386, 391, 404, 409, 413, 415)
- `_search_google_cse()` (~6 print calls around lines 421, 472, 477, 490, 497)
- `_search_vertex_ai()` (~9 print calls around lines 537, 573, 585, 591, 607, 614, 618, 620)
- `_discover_employees()` (~3 print calls around lines 626, 635, 652)
- `find_hiring_manager()` (line 660)
- `find_senior_ic()` (line 667)
- `find_bc_alumni()` (line 674)
- `find_recruiter()` (line 681)
- `find_bridge_contact()` (lines 691, 696, 704)

Total: ~40 replacements. Use `replace_all` with `print(f"` → `_log(f"` scoped to these methods, or use a global replace since all `print(f"` in this file are in discovery methods.

- [ ] **Step 3: Verify the module still loads**

Run: `python3 -c "from discovery_api import ContactDiscoverer, _thread_ctx, _log; print('OK')"`
Expected: `OK`

---

### Task 2: Add `max_contacts` parameter to search methods in `discovery_api.py`

**Files:**
- Modify: `discovery_api.py:318` (`_search_tavily`)
- Modify: `discovery_api.py:504` (`_search_vertex_ai`)
- Modify: `discovery_api.py:418` (`_search_google_cse`)
- Modify: `discovery_api.py:623` (`_discover_employees`)
- Modify: `discovery_api.py:659-711` (all `find_*` public methods)

- [ ] **Step 1: Add `max_contacts` to `_search_tavily()`**

Change the signature at line 318:
```python
def _search_tavily(self, company: str, keyword: str, domain_keywords: Optional[List[str]] = None, is_alumni_check: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
```

Replace the two early-stop checks:
- Line 359: `if len(results) >= 10:` → `if len(results) >= max_contacts:`
- Line 406: `if len(results) >= 10:` → `if len(results) >= max_contacts:`

- [ ] **Step 2: Add `max_contacts` to `_search_vertex_ai()`**

Change the signature at line 504:
```python
def _search_vertex_ai(self, company: str, keyword: str, domain_keywords: Optional[List[str]] = None, is_alumni_check: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
```

Replace the two early-stop checks:
- Line 533: `if len(results) >= 10:` → `if len(results) >= max_contacts:`
- Line 540: `while offset <= 20 and len(results) < 10:` → `while offset <= 20 and len(results) < max_contacts:`

- [ ] **Step 3: Add `max_contacts` to `_search_google_cse()`**

Change the signature at line 418. Find any `>= 10` early-stop checks and replace with `>= max_contacts`.

- [ ] **Step 4: Add `max_contacts` to `_discover_employees()`**

Change the signature at line 623:
```python
def _discover_employees(self, company: str, keyword: str, domain_keywords: Optional[List[str]] = None, is_alumni_check: bool = False, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
```

Pass `max_contacts` through to each search call:
- Line 636: `self._search_vertex_ai(company, keyword, domain_keywords, is_alumni_check, location, is_remote, company_url)` → `self._search_vertex_ai(company, keyword, domain_keywords, is_alumni_check, location, is_remote, company_url, max_contacts=max_contacts)`
- Line 638: same for `_search_tavily`
- Line 642: same for `_search_tavily`
- Line 644: same for `_search_vertex_ai`
- Line 649: same for `_search_google_cse`

- [ ] **Step 5: Add `max_contacts` to all public `find_*` methods**

Each method gets `max_contacts: int = 10` added to its signature and passes it through to `_discover_employees()`:

`find_hiring_manager()` at line 659:
```python
def find_hiring_manager(self, company: str, team_name: str, domain_keywords: Optional[List[str]] = None, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
    _log(f"\n-> Discovering Hiring Managers for {team_name} at {company}...")
    targets = self._discover_employees(company, f"Director of {team_name}", domain_keywords, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
```

`find_senior_ic()` at line 666:
```python
def find_senior_ic(self, company: str, functional_role: str, domain_keywords: Optional[List[str]] = None, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
    _log(f"\n-> Discovering Senior ICs for {functional_role} at {company}...")
    targets = self._discover_employees(company, f"Senior {functional_role}", domain_keywords, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
```

`find_bc_alumni()` at line 673:
```python
def find_bc_alumni(self, company: str, domain_keywords: Optional[List[str]] = None, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
    _log(f"\n-> Discovering Boston College Alumni at {company}...")
    targets = self._discover_employees(company, "Boston College", domain_keywords, is_alumni_check=True, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
```

`find_recruiter()` at line 680:
```python
def find_recruiter(self, company: str, team_name: str, domain_keywords: Optional[List[str]] = None, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
    _log(f"\n-> Discovering Recruiters for {team_name} at {company}...")
    targets = self._discover_employees(company, "Technical Recruiter", domain_keywords, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
    if not targets:
        targets = self._discover_employees(company, "Talent Acquisition", domain_keywords, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
```

`find_bridge_contact()` at line 689:
```python
def find_bridge_contact(self, company: str, primary_team: str, cross_functional_teams: List[str], domain_keywords: Optional[List[str]] = None, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
    _log(f"\n-> Discovering Bridge Contacts (Peers) on {primary_team} at {company}...")
    # ... pass max_contacts to both _discover_employees calls at lines 697 and 705
```

- [ ] **Step 6: Verify module still loads and default behavior unchanged**

Run: `python3 -c "from discovery_api import ContactDiscoverer; print('OK')"`
Expected: `OK`

---

### Task 3: Parallel persona discovery in `main.py`

**Files:**
- Modify: `main.py:1-14` (imports)
- Modify: `main.py:142-148` (sequential discovery calls → parallel)

- [ ] **Step 1: Add imports and constants**

Add to the imports at the top of `main.py`:
```python
from concurrent.futures import ThreadPoolExecutor
from discovery_api import _thread_ctx
```

Add constants after the `process_batch` function definition (around line 96, inside the function or as module-level):
```python
DISCOVERY_POOL_TARGET = 20
PER_PERSONA_TARGET = 4
```

- [ ] **Step 2: Add `_discover_with_tag` helper**

Add this function before `process_batch()` (around line 94):
```python
def _discover_with_tag(tag, fn, *args, **kwargs):
    """Set thread-local persona tag before calling discovery."""
    _thread_ctx.persona_tag = tag
    try:
        return fn(*args, **kwargs)
    finally:
        _thread_ctx.persona_tag = ''
```

- [ ] **Step 3: Replace sequential discovery with parallel**

Replace lines 142-148:
```python
            print("\n[2/4] Discovering Relevant Contacts...")
            
            managers = discoverer.find_hiring_manager(jd_data.company_name, jd_data.approximate_team_name, jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote, company_url=company_url)
            recruiters = discoverer.find_recruiter(jd_data.company_name, jd_data.approximate_team_name, jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote, company_url=company_url)
            bridge_contacts = discoverer.find_bridge_contact(jd_data.company_name, jd_data.approximate_team_name, getattr(jd_data, 'cross_functional_teams', []), jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote, company_url=company_url)
            alumni = discoverer.find_bc_alumni(jd_data.company_name, jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote, company_url=company_url)
            peers = discoverer.find_senior_ic(jd_data.company_name, jd_data.role_title.replace("Senior", "").strip(), jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote, company_url=company_url)
```

With:
```python
            print("\n[2/4] Discovering Relevant Contacts (parallel)...")
            
            # Common kwargs for all discovery calls
            _common = dict(
                prefer_linkedin=prefer_linkedin,
                location=jd_data.location,
                is_remote=jd_data.is_remote,
                company_url=company_url,
                max_contacts=PER_PERSONA_TARGET,
            )
            
            with ThreadPoolExecutor(max_workers=5) as pool:
                f_mgr = pool.submit(_discover_with_tag, "HM",
                    discoverer.find_hiring_manager,
                    jd_data.company_name, jd_data.approximate_team_name,
                    jd_data.domain_keywords, **_common)
                f_rec = pool.submit(_discover_with_tag, "REC",
                    discoverer.find_recruiter,
                    jd_data.company_name, jd_data.approximate_team_name,
                    jd_data.domain_keywords, **_common)
                f_br = pool.submit(_discover_with_tag, "PEER",
                    discoverer.find_bridge_contact,
                    jd_data.company_name, jd_data.approximate_team_name,
                    getattr(jd_data, 'cross_functional_teams', []),
                    jd_data.domain_keywords, **_common)
                f_al = pool.submit(_discover_with_tag, "ALUM",
                    discoverer.find_bc_alumni,
                    jd_data.company_name, jd_data.domain_keywords, **_common)
                f_ic = pool.submit(_discover_with_tag, "IC",
                    discoverer.find_senior_ic,
                    jd_data.company_name,
                    jd_data.role_title.replace("Senior", "").strip(),
                    jd_data.domain_keywords, **_common)
            
            managers = f_mgr.result()
            recruiters = f_rec.result()
            bridge_contacts = f_br.result()
            alumni = f_al.result()
            peers = f_ic.result()
```

- [ ] **Step 4: Verify parallel discovery works**

Run: `python3 -c "from main import process_batch; print('Import OK')"`
Expected: `Import OK`

---

### Task 4: Sequential top-up pass in `main.py`

**Files:**
- Modify: `main.py` (after the dedup block, around line 172, before volume balance)

- [ ] **Step 1: Add top-up logic after dedup and before volume balance**

Insert after the Phase 2 Fallback block (after line 185) and before the volume balance block (line 187):

```python
            # Top-up: if pool < DISCOVERY_POOL_TARGET, expand personas that hit their cap
            total_unique = sum(len(v) for v in persona_pools.values())
            if total_unique < DISCOVERY_POOL_TARGET:
                shortfall = DISCOVERY_POOL_TARGET - total_unique
                expandable_order = ['hiring_manager', 'recruiter', 'bridge_contact', 'senior_ic']
                _common_topup = dict(
                    prefer_linkedin=prefer_linkedin,
                    location=jd_data.location,
                    is_remote=jd_data.is_remote,
                    company_url=company_url,
                )
                # Map persona to (discovery_fn, args)
                _persona_fn_map = {
                    'hiring_manager': (discoverer.find_hiring_manager, [jd_data.company_name, jd_data.approximate_team_name, jd_data.domain_keywords]),
                    'recruiter': (discoverer.find_recruiter, [jd_data.company_name, jd_data.approximate_team_name, jd_data.domain_keywords]),
                    'bridge_contact': (discoverer.find_bridge_contact, [jd_data.company_name, jd_data.approximate_team_name, getattr(jd_data, 'cross_functional_teams', []), jd_data.domain_keywords]),
                    'senior_ic': (discoverer.find_senior_ic, [jd_data.company_name, jd_data.role_title.replace("Senior", "").strip(), jd_data.domain_keywords]),
                }
                
                for persona in expandable_order:
                    if shortfall <= 0:
                        break
                    if len(persona_pools[persona]) < PER_PERSONA_TARGET:
                        continue  # this persona was already sparse, skip
                    
                    bonus = min(shortfall, 3)
                    fn, args = _persona_fn_map[persona]
                    _thread_ctx.persona_tag = "TOP-UP"
                    try:
                        extra = fn(*args, **_common_topup, max_contacts=PER_PERSONA_TARGET + bonus)
                    finally:
                        _thread_ctx.persona_tag = ''
                    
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

Note: The existing `total_unique` calculation at line 174 will be replaced by the one above since we moved it. Remove the duplicate.

---

### Task 5: Extract `_apply_enrichment_filter()` helper in `main.py`

**Files:**
- Modify: `main.py` (add helper function, refactor inline filter)

- [ ] **Step 1: Add helper function before `process_batch()`**

Add this function around line 94 (near `_discover_with_tag`):

```python
def _apply_enrichment_filter(contacts, company, company_url):
    """Mark contacts as _filtered_out if they fail company-match or alumni checks.
    Returns the list with flags set (does NOT remove them)."""
    for t in contacts:
        if not t.get("_enriched"):
            continue
        if t.get("persona") == "bc_alumni" and not t.get("is_boston_college_alum"):
            print(f"   [Enrichment Filter] {t.get('name')} is NOT a BC alum "
                  f"(schools: {', '.join(t.get('schools', []))}). Removing.")
            t["_filtered_out"] = True
            continue
        enriched_co = t.get("enriched_company") or ""
        if enriched_co and not _company_matches(enriched_co, company, company_url):
            print(f"   [Enrichment Filter] {t.get('name')} works at "
                  f"'{enriched_co}', not '{company}'. Removing.")
            t["_filtered_out"] = True
    return contacts
```

- [ ] **Step 2: Replace inline filter with helper call**

Replace lines 222-243:
```python
                # Post-enrichment verification using full profile data
                for t in all_targets:
                    if not t.get("_enriched"):
                        continue

                    # Alumni check: confirm BC education from actual profile data
                    if t.get("persona") == "bc_alumni" and not t.get("is_boston_college_alum"):
                        print(f"   [Enrichment Filter] {t.get('name')} is NOT a BC alum (schools: {', '.join(t.get('schools', []))}). Removing.")
                        t["_filtered_out"] = True
                        continue

                    # Company match check: verify enriched_company matches target company
                    enriched_co = t.get("enriched_company") or ""
                    if enriched_co and not _company_matches(enriched_co, company, company_url):
                        print(f"   [Enrichment Filter] {t.get('name')} works at '{enriched_co}', not '{company}'. Removing.")
                        t["_filtered_out"] = True

                before_count = len(all_targets)
                all_targets = [t for t in all_targets if not t.get("_filtered_out")]
                filtered_count = before_count - len(all_targets)
                if filtered_count:
                    print(f"   [Enrichment Filter] Removed {filtered_count} false positives using LinkedIn profile data.")
```

With:
```python
                # Post-enrichment verification using full profile data
                contacts_before_filter = list(all_targets)
                _apply_enrichment_filter(all_targets, company, company_url)
                before_count = len(all_targets)
                all_targets = [t for t in all_targets if not t.get("_filtered_out")]
                filtered_count = before_count - len(all_targets)
                if filtered_count:
                    print(f"   [Enrichment Filter] Removed {filtered_count} false positives using LinkedIn profile data.")
```

---

### Task 6: Add backfill loop in `main.py`

**Files:**
- Modify: `main.py` (insert after enrichment filter block, before email generation)

- [ ] **Step 1: Add backfill constants**

Add near the existing `MAX_TOTAL` and `MAX_PER_PERSONA` constants (line 188):
```python
            MAX_BACKFILL_ROUNDS = 2
```

- [ ] **Step 2: Add backfill loop**

Insert after the enrichment filter block (after the `"Removed {filtered_count} false positives"` print) and before the `print("\n[3/4] Generating Personalized Emails...")` line:

```python
                # --- Enrichment Backfill ---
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

                    # Over-enrich at 2x deficit to reduce backfill rounds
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
                    before_bf = len(replacements)
                    replacements = [t for t in replacements if not t.get('_filtered_out')]
                    filtered_bf = before_bf - len(replacements)

                    if filtered_bf:
                        print(f"   [Enrichment Filter] Removed {filtered_bf} false positives in backfill round {backfill_round+1}.")

                    all_targets.extend(replacements[:MAX_TOTAL - len(all_targets)])
                    print(f"   [Backfill Round {backfill_round+1}] +{len(replacements)} survived. Total: {len(all_targets)}/{MAX_TOTAL}")
```

- [ ] **Step 3: Verify the full module loads**

Run: `python3 -c "from main import process_batch; print('OK')"`
Expected: `OK`

---

### Task 7: End-to-end test run

**Files:**
- No file changes — verification only

- [ ] **Step 1: Run the full pipeline**

Run: `python3 main.py`

Expected behavior:
1. Route config prints as before
2. `[2/4] Discovering Relevant Contacts (parallel)...` appears
3. Log lines show persona prefixes: `[HM]`, `[REC]`, `[PEER]`, `[ALUM]`, `[IC]`
4. Interleaved output from parallel threads (all prefixed)
5. `[Volume Balance]` shows ~20 contacts in pool (not 40+)
6. `[2.5/4] Enriching contacts via LinkedIn API...` enriches 10
7. If false positives filtered: `[Backfill Round 1]` fires, enriches 2x deficit
8. Email drafts created in Gmail
9. Total emails should be 8-10 per JD (up from 3-6)

- [ ] **Step 2: Verify API call reduction**

Check the output for:
- Fewer `[Tavily] Round` / `[Vertex AI] Round` lines per persona (should stop after finding 4, not 10)
- `[Top-Up]` lines only appear if total pool < 20
- No errors or tracebacks from threading

- [ ] **Step 3: Commit**

```bash
git add main.py discovery_api.py
git commit -m "feat: add enrichment backfill loop + parallel persona discovery

- Backfill loop pulls replacement contacts when enrichment filtering
  removes false positives (2x over-enrichment for speed)
- Parallel persona discovery via ThreadPoolExecutor (~4x speedup)
- Thread-local persona prefixes for interleaved log readability
- Per-persona cap of 4 contacts with sequential top-up to ~20 pool
- max_contacts parameter for search methods to reduce API calls

Co-Authored-By: Claude Opus 4.6 <noreply@anthropic.com>"
```
