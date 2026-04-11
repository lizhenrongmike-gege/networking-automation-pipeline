# Pipeline Speed Optimization — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cut per-company pipeline time from ~4.5 min to ~2 min by eliminating sequential bottlenecks and redundant API calls.

**Architecture:** The pipeline currently processes companies sequentially, and within each company, stages 2.5 (enrichment), 3 (email gen), and 4 (draft creation) are fully sequential per-contact. The plan parallelizes enrichment, batches email generation, eliminates the wasteful top-up phase, caches negative NLP results, and pipelines email gen with draft creation.

**Tech Stack:** Python 3.13, ThreadPoolExecutor, OpenAI API (gpt-4o, gpt-4o-mini), Tavily, BrightData REST, Gmail API

---

## Bottleneck Analysis (from 7-company test run, ~32 min total)

| Bottleneck | Count | Est. Time | Why It's Slow |
|---|---|---|---|
| **Sequential top-up discovery** | 167 log lines across 7 companies | ~8 min | Runs AFTER parallel discovery, sequentially per persona. Repeats searches that already ran. |
| **LLM verification calls** | 232 calls | ~4 min | Each is a gpt-4o-mini call (~1s). Runs serially within each search round. |
| **Sequential enrichment** | 89 BrightData calls | ~3 min | `enrich_contacts()` loops one-by-one. BrightData REST supports parallel. |
| **Sequential email gen + research** | 33 emails, each with 2 Tavily + 1 LLM research + 1 GPT-4o gen | ~6 min | Fully serial: research → generate → draft → 4s sleep → next |
| **4s rate-limit sleep per draft** | 33 drafts × 4s = 132s | ~2 min | Gmail API rate limit is 250 quota units/sec. Drafts.create costs 10 units. 4s is wildly conservative. |
| **NLP email discovery retries** | 29 calls (no negative caching) | ~1.5 min | Same domain retried when first attempt returns None |
| **Backfill enrichment rounds** | 16 rounds | ~2 min | Each round enriches serially, then filters, then loops |

**Total estimated overhead: ~26 min of waste in a 32 min run.**

---

## Task 1: Eliminate Sequential Top-Up — Increase Initial Parallel Budget

The top-up phase reruns the SAME persona searches that already ran in parallel, but sequentially. It exists because `PER_PERSONA_TARGET=4` is too low to reach `DISCOVERY_POOL_TARGET=20`. Instead: raise per-persona targets so the initial parallel phase finds enough contacts, making top-up unnecessary.

**Files:**
- Modify: `main.py:157-158` (constants)
- Modify: `main.py:346-391` (delete top-up block)

- [ ] **Step 1: Raise parallel budget and delete top-up**

In `main.py`, change the constants:
```python
DISCOVERY_POOL_TARGET = 20
PER_PERSONA_TARGET = 6  # was 4 — 5 personas × 6 = 30 pool, enough after dedup
```

Delete the entire top-up block (lines 346-391) — from the comment `# Top-up: if pool < DISCOVERY_POOL_TARGET` through the `if new_count:` print statement. The Phase 2 fallback (broad search for <5 contacts) at line 332-344 stays as-is.

```python
            # Phase 2 Fallback: if total unique contacts < 5, do a broad search
            total_unique = sum(len(v) for v in persona_pools.values())
            if total_unique < 5:
                print(f"\n   [Auto-Detect] Phase 1 found only {total_unique} contacts. Triggering Phase 2 broad search...")
                broad_targets = discoverer.find_all_employees_broad(company, jd_text[:500], location=jd_data.location, is_remote=jd_data.is_remote, company_url=company_url)
                for t in broad_targets:
                    url = t.get('linkedin_url', '')
                    if url and url not in seen_urls:
                        p = t.get('persona', 'senior_ic')
                        if p not in persona_pools:
                            p = 'senior_ic'
                        persona_pools[p].append(t)
                        seen_urls.add(url)

            # Balanced selection: alumni first, then round-robin across other personas
            MAX_TOTAL = 10
```

- [ ] **Step 2: Verify the pipeline still discovers enough contacts**

Run: `cd /Users/lizhenrong/Downloads/networking_automatic_workflow && source venv/bin/activate && python -c "
from main import process_batch
# Test with one company only by temporarily setting min_row=2 max iteration to 1
"`

Expected: Each company discovers 10+ contacts in the parallel phase. No `[TOP-UP]` log lines appear.

- [ ] **Step 3: Commit**

```bash
git add main.py
git commit -m "perf: eliminate sequential top-up by raising parallel persona budget to 6"
```

---

## Task 2: Cache Negative NLP Email Discovery Results

When `_discover_email_format()` returns `None`, it's not cached. Other threads and the BillionVerify fallback retry it. Seen: `intel.wd1` (51 calls), `ryzlinkcorporation.com` (26 calls).

**Files:**
- Modify: `discovery_api.py:274-287` (inside `_find_verified_email`, after NLP discovery)

- [ ] **Step 1: Cache None results**

In `discovery_api.py`, in the `_find_verified_email` method, inside the `with domain_lock:` block, after NLP discovery returns, cache failures too. Find this code:

```python
                # ATTEMPT NLP EMAIL FORMAT DISCOVERY FIRST
                discovered_idx = self._discover_email_format(domain)
                if discovered_idx is not None:
                    predicted_email = permutations[discovered_idx]
```

Add a negative cache after the NLP block — insert BEFORE the permutator fallback (`_log(f"   [Permutator] Generated..."`):

```python
                if discovered_idx is None:
                    # Cache the failure so other threads don't retry
                    self.verified_domain_patterns[domain] = -1
```

And update the cache-hit check at line 251-256 to handle `-1`:

```python
            if domain in self.verified_domain_patterns:
                pattern_idx = self.verified_domain_patterns[domain]
                if pattern_idx == -1:
                    _log(f"   [Cache] No known pattern for {domain}, using first.last default")
                    return permutations[0]  # first.last as safe default
                if pattern_idx < len(permutations):
                    cached_email = permutations[pattern_idx]
                    _log(f"   [Cache] Using verified pattern for {domain}: {cached_email}")
                    return cached_email
```

Also update the second cache check (after acquiring the lock, line 266-271) identically.

- [ ] **Step 2: Verify NLP discovery is only called once per domain**

Run the pipeline for one company and grep:
```bash
grep "NLP Email Discovery" output.log | sort | uniq -c | sort -rn | head
```
Expected: Each domain appears at most once.

- [ ] **Step 3: Commit**

```bash
git add discovery_api.py
git commit -m "perf: cache negative NLP email discovery results to prevent retry storms"
```

---

## Task 3: Parallelize BrightData Enrichment

`enrich_contacts()` in `enrichment_router.py` loops serially. BrightData REST is a stateless API — safe to parallelize.

**Files:**
- Modify: `enrichment_router.py:370-401` (`enrich_contacts` method)

- [ ] **Step 1: Add ThreadPoolExecutor to enrich_contacts**

Replace the serial loop in `enrich_contacts`:

```python
    def enrich_contacts(self, contacts: List[Dict]) -> List[Dict]:
        """Enrich a list of contacts using parallel requests."""
        enriched_total = 0

        def _enrich_one_contact(contact):
            url = contact.get("linkedin_url", "")
            if not _extract_linkedin_username(url):
                return None
            result, used_route = self._enrich_with_fallback(contact)
            return (contact, result, used_route)

        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = [pool.submit(_enrich_one_contact, c) for c in contacts]

        for future in futures:
            outcome = future.result()
            if outcome is None:
                continue
            contact, result, used_route = outcome

            if result:
                contact["name"] = result.get("full_name") or contact.get("name")
                contact["first_name"] = result.get("first_name") or contact.get("first_name", "")
                contact["last_name"] = result.get("last_name") or contact.get("last_name", "")
                contact["enriched_title"] = result.get("current_title", "")
                contact["enriched_company"] = result.get("current_company", "")
                contact["city"] = result.get("location") or contact.get("city", "")
                contact["schools"] = result.get("schools", [])
                contact["is_boston_college_alum"] = result.get("is_boston_college_alum", False)
                contact["enrichment_text"] = result.get("experience_summary", "")
                contact["_enriched"] = True
                contact["_enriched_by"] = used_route
                enriched_total += 1
                self._stats[used_route]["success"] += 1
                print(f"   [Enriched/{used_route}] {contact.get('name')} — "
                      f"{contact.get('enriched_title')} at {contact.get('enriched_company')} | "
                      f"{contact.get('city')} | Schools: {', '.join(contact.get('schools', [])) or 'N/A'}")
            else:
                self._stats["snippet_only"]["success"] += 1

        self._print_summary(len(contacts), enriched_total)
        return contacts
```

Add `from concurrent.futures import ThreadPoolExecutor` to the imports at the top of `enrichment_router.py`.

- [ ] **Step 2: Verify enrichment still works**

Run pipeline for one company. Check that all 10 contacts are enriched and the enrichment filter still catches false positives.

- [ ] **Step 3: Commit**

```bash
git add enrichment_router.py
git commit -m "perf: parallelize BrightData enrichment with 5 concurrent workers"
```

---

## Task 4: Parallelize Pre-Email Research (batch all contacts before email gen)

Currently: for each contact, research → generate → draft → sleep → next. The research phase (2 Tavily searches + 1 LLM distill) takes ~3-5s per contact and is completely independent across contacts.

**Files:**
- Modify: `main.py:483-521` (the email generation loop)

- [ ] **Step 1: Batch pre-email research in parallel before email generation**

Replace the sequential email generation loop in `main.py`:

```python
            print("\n[3/4] Generating Personalized Emails...")

            # Pre-email research: batch all contacts in parallel
            research_briefs = {}
            if is_route_enabled("pre_email_research"):
                from concurrent.futures import ThreadPoolExecutor as _TP
                def _research_one(target):
                    return (target.get('name'), researcher.research_recipient(
                        target.get('name', ''), target.get('company', '')))
                with _TP(max_workers=5) as rpool:
                    futures = [rpool.submit(_research_one, t) for t in all_targets if t.get("email")]
                for f in futures:
                    name, brief = f.result()
                    research_briefs[name] = brief

            generated_count = 0
            for target in all_targets:
                if target.get("_enriched"):
                    if target.get("enriched_title"):
                        target["title"] = target["enriched_title"]
                    if target.get("enriched_company"):
                        target["company"] = target["enriched_company"]

                if not target.get("email"):
                    print(f"Skipping {target.get('name')} - No email found.")
                    continue

                print(f"-> Drafting email for {target.get('name')} ({target.get('persona')})")
                research_brief = research_briefs.get(target.get('name'), {})
                email_content = email_gen.generate_email(target['persona'], jd_data.model_dump(), target, research_brief=research_brief)

                draft_id = scheduler.create_draft(target.get('email'), email_content['subject'], email_content['body'], target.get('state'))
                if draft_id:
                    print(f"   [Success] Draft {draft_id} created in Gmail.")
                    generated_count += 1
                else:
                    print(f"   [Dry Run] Gmail auth missing, writing to local file instead.")
                    safe_name = target['name'].replace(' ', '_').replace('/', '_')
                    draft_path = os.path.join("drafts", f"draft_{safe_name}.txt")
                    with open(draft_path, "w", encoding='utf-8') as f_out:
                        f_out.write(f"TO: {target.get('email')}\nSUBJECT: {email_content['subject']}\n\n{email_content['body']}")
                    generated_count += 1

                # Reduced rate limit: Gmail Drafts.create costs 10 quota units, limit is 250/sec
                time.sleep(1)

            total_generated += generated_count
```

Note: the rate-limit sleep is reduced from 4s to 1s. Gmail's quota is 250 units/sec, and `drafts.create` costs 10 units. Even at 1s intervals, we're at 10 units/sec — 4% of the limit.

- [ ] **Step 2: Verify emails are still personalized with research**

Run for one company. Check that `[Pre-Email Research] Found intel:` lines still appear, and email drafts contain personalized content.

- [ ] **Step 3: Commit**

```bash
git add main.py
git commit -m "perf: parallelize pre-email research and reduce draft sleep to 1s"
```

---

## Task 5: Parallelize Email Generation Itself

GPT-4o email generation takes ~2-3s per contact. With 10 contacts per company, that's 20-30s of serial LLM calls. These are independent and can run in parallel.

**Files:**
- Modify: `main.py` (the email generation loop from Task 4)

- [ ] **Step 1: Generate all emails in parallel, then create drafts sequentially**

Replace the email generation portion of the loop (within the block modified in Task 4):

```python
            # Generate all emails in parallel
            from concurrent.futures import ThreadPoolExecutor as _TP

            email_targets = []
            for target in all_targets:
                if target.get("_enriched"):
                    if target.get("enriched_title"):
                        target["title"] = target["enriched_title"]
                    if target.get("enriched_company"):
                        target["company"] = target["enriched_company"]
                if not target.get("email"):
                    print(f"Skipping {target.get('name')} - No email found.")
                    continue
                email_targets.append(target)

            def _gen_email(target):
                brief = research_briefs.get(target.get('name'), {})
                content = email_gen.generate_email(target['persona'], jd_data.model_dump(), target, research_brief=brief)
                return (target, content)

            with _TP(max_workers=4) as epool:
                email_futures = [epool.submit(_gen_email, t) for t in email_targets]

            generated_count = 0
            for f in email_futures:
                target, email_content = f.result()
                print(f"-> Drafting email for {target.get('name')} ({target.get('persona')})")
                draft_id = scheduler.create_draft(target.get('email'), email_content['subject'], email_content['body'], target.get('state'))
                if draft_id:
                    print(f"   [Success] Draft {draft_id} created in Gmail.")
                    generated_count += 1
                else:
                    safe_name = target['name'].replace(' ', '_').replace('/', '_')
                    draft_path = os.path.join("drafts", f"draft_{safe_name}.txt")
                    with open(draft_path, "w", encoding='utf-8') as f_out:
                        f_out.write(f"TO: {target.get('email')}\nSUBJECT: {email_content['subject']}\n\n{email_content['body']}")
                    generated_count += 1
                time.sleep(1)

            total_generated += generated_count
```

- [ ] **Step 2: Verify email quality is maintained**

Run for one company. Spot-check 2-3 drafts in Gmail to confirm they're personalized and not duplicated.

- [ ] **Step 3: Commit**

```bash
git add main.py
git commit -m "perf: parallelize email generation with 4 concurrent GPT-4o workers"
```

---

## Task 6: Skip Recruiter Fallback Search When First Search Succeeds

In `discovery_api.py`, `find_recruiter()` always runs a second search for "Talent Acquisition" if "Technical Recruiter" finds nothing. But when the first search succeeds, no fallback is needed. This is already correct — but the `_discover_employees` method itself always tries Vertex AI as fallback even when Tavily found contacts. Same for top-up.

**Files:**
- Modify: `discovery_api.py:676-707` (`_discover_employees` method)

- [ ] **Step 1: Add early exit when enough contacts found**

The current code already has `if not results` guards. No change needed here — this task is a verification check.

Verify: In the log output, when Tavily finds 4+ contacts, Vertex AI should NOT fire for that persona. Grep:
```bash
grep -B1 "Vertex AI.*Round" output.log | grep -c "Tavily.*Found"
```

If Vertex AI fires after Tavily succeeds, add `if len(results) >= max_contacts: return results` guards.

- [ ] **Step 2: Commit (if changes needed)**

```bash
git add discovery_api.py
git commit -m "perf: skip Vertex AI fallback when Tavily finds enough contacts"
```

---

## Expected Impact

| Optimization | Time Saved (est.) |
|---|---|
| Eliminate top-up | ~8 min (167 redundant searches) |
| Negative NLP cache | ~1.5 min (avoid 50+ retries) |
| Parallel enrichment | ~2 min (10 serial → 5 parallel) |
| Parallel research | ~2 min (10 serial Tavily batches) |
| Parallel email gen | ~2 min (10 serial GPT-4o → 4 parallel) |
| Reduced draft sleep (4s→1s) | ~1.5 min (33 drafts × 3s saved) |
| **Total** | **~17 min saved → ~15 min for 7 companies (~2 min/company)** |

---

## Execution Order

Tasks 1-2 are independent. Task 3 is independent. Tasks 4-5 build on each other (do 4 first). Task 6 is a verification.

Recommended parallel groups:
- **Group A (parallel):** Task 1, Task 2, Task 3
- **Group B (sequential):** Task 4 → Task 5
- **Group C (independent):** Task 6
