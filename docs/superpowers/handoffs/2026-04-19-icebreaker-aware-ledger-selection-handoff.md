# Handoff — Icebreaker-Aware Career Ledger Selection

**Date:** 2026-04-19
**Previous session:** First end-to-end test of the two-layer HM drafter (`HM_ONLY=1`, `gpt-4.1` + `gpt-5`). See Obsidian note `01 Projects/Automatic Networking Machine/2026-04-19 Two-Layer Drafter E2E Test.md` for run details.
**Status:** Two-layer drafter fully landed (Tasks 1–12, plan `docs/superpowers/plans/2026-04-17-two-layer-email-drafter.md`). Two-layer path confirmed working end-to-end. Two quality-related tweaks already applied this session (proof-line quoting artifact fixed). **The next iteration targets the single biggest remaining quality issue: the proof line is not aware of the icebreaker topic.**

---

## 1. The Problem in One Sentence

The **icebreaker** quotes the *recipient's own post/profile line* (from `bundle.best_signal_quote`), but the **proof line** is selected from `career_ledger.yaml` using a keyword bag that is dominated by the **JD fields** — the icebreaker topic barely influences which achievement is picked. Result: the proof line often sits on a different subject than the opener, so the email reads as two unrelated fragments stapled together.

### Concrete example from the 2026-04-19 run
- **Zheng Luo's email (worked well by accident):** icebreaker quoted his LinkedIn line about *"power electronics, DC/DC, LED driver, AC/DC, battery chargers"*. Proof line happened to be the "200 beta users" semiconductor-ish achievement, which was close enough.
- **Randy Frederick's email:** icebreaker quoted MPS's Q1 results announcement. Proof line was the same "200 beta users" achievement, which had nothing to do with earnings / Q1 call narratives. Disconnect.

---

## 2. Why It Happens — Current Matching Logic

File: `email_generator.py:313-377`

```python
def _scored_achievements(self, jd_data: dict, extra_keywords=None):
    jd_keywords = set()
    for field in ['core_skills', 'domain_keywords', 'niche_tech_stack']:
        for kw in jd_data.get(field, []):
            jd_keywords.add(kw.lower().strip())
    for word in jd_data.get('role_title', '').lower().split():
        if word not in ('senior', 'junior', 'lead', 'the', 'a', 'an', 'of', 'at', 'for', 'and', 'in'):
            jd_keywords.add(word)
    for kw in (extra_keywords or []):
        if kw:
            jd_keywords.add(kw.lower().strip())

    scored = []
    for role_entry in self.career_ledger.get('work_experience', []):
        for ach in role_entry.get('achievements', []):
            keywords = [kw.lower() for kw in ach.get('keywords_natural', [])]
            score = len(jd_keywords & set(keywords))   # ← flat intersection count
            if score > 0:
                scored.append((score, role_entry.get('role', ''), role_entry.get('company', ''), ach))
    ...
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored
```

**The caller** (`_generate_email_two_layer` at `email_generator.py:813-815`) already passes `bundle.topical_overlap_keywords` in as `extra_keywords`:

```python
achievement = self._select_proof_point(jd_data, extra_keywords=list(bundle.topical_overlap_keywords))
```

But `topical_overlap_keywords` is:
- A small list (2–3 items) that **Layer 1 explicitly produced to capture JD–recipient overlap** — so it's already JD-biased.
- Merged into the same flat set as `core_skills`, `domain_keywords`, `niche_tech_stack`, `role_title` words. **No weighting.** A 20-word JD keyword dump drowns out the 2–3 recipient keywords.

The `bundle.best_signal_quote` itself — the actual sentence from the recipient's post or profile that the icebreaker will quote — is **never passed to `_scored_achievements` at all**.

---

## 3. What "Icebreaker-Aware" Means

We want the proof line to pick an achievement that is **topically close to `best_signal_quote`**, with the JD keywords acting as a tiebreaker — not the other way around.

### Worked example

**`best_signal_quote`**: *"We just shipped an agent framework that lets customers spin up a dedicated agent per document type in under an hour."*

**JD (Founding Solutions Engineer)**: `core_skills=[SQL, Python, API, post-sales]`, `domain_keywords=[B2B SaaS, AI agents, finance automation]`, `role_title="Founding Solutions Engineer"`.

**Two candidate achievements in the ledger:**
1. Built a LangGraph agent that automated 80% of post-sales onboarding tickets. `keywords_natural=[langgraph, agent, post-sales, b2b-saas]`
2. Shipped product to 200 beta users via influencer-driven TikTok campaign. `keywords_natural=[beta-users, campaign, tiktok, go-to-market]`

**Current behavior (flat intersection):** both match some JD keywords. Depending on raw counts, the TikTok one could score higher.

**Icebreaker-aware behavior:** `best_signal_quote` keywords are `{agent, framework, customers, document, workflow}`. Achievement #1 has `agent` in `keywords_natural` → gets a **heavy boost**. Achievement #2 has none → no boost. #1 wins by a clear margin regardless of raw JD keyword counts.

---

## 4. Design — Weighted Scoring

### 4.1 Extract icebreaker keywords

Add a new helper in `email_generator.py`:

```python
_STOP_WORDS = {  # common English stop words + corporate filler
    "a", "an", "the", "and", "or", "but", "is", "are", "was", "were", "be",
    "been", "being", "have", "has", "had", "do", "does", "did", "will", "would",
    "could", "should", "may", "might", "must", "can", "of", "to", "in", "on",
    "at", "for", "with", "by", "from", "as", "that", "this", "these", "those",
    "it", "its", "our", "we", "i", "you", "your", "my", "their", "his", "her",
    "just", "very", "really", "also", "so", "than", "then", "quite",
    # drafter-specific filler
    "team", "company", "role", "build", "building", "built", "help", "helping",
}


def _extract_topic_keywords(text: str, max_kws: int = 8) -> list[str]:
    """Pull content-bearing tokens from a short passage.
    Returns lowercased, de-duplicated tokens of length ≥ 3, not in _STOP_WORDS.
    Cap at max_kws to keep the weighted score bounded.
    """
    if not text:
        return []
    import re
    tokens = re.findall(r"[a-zA-Z][a-zA-Z0-9\-]{2,}", text.lower())
    seen: list[str] = []
    for tok in tokens:
        if tok in _STOP_WORDS:
            continue
        if tok not in seen:
            seen.append(tok)
        if len(seen) >= max_kws:
            break
    return seen
```

Keep it lexical and deterministic — no LLM call. We're already inside a Python template loop and must not add latency here.

### 4.2 Weighted scoring

Rewrite `_scored_achievements` to accept an optional `icebreaker_keywords` list and weight it heavily:

```python
_ICEBREAKER_WEIGHT = 3   # each icebreaker-keyword hit counts 3× a JD-keyword hit


def _scored_achievements(self, jd_data: dict, extra_keywords=None,
                        icebreaker_keywords=None):
    jd_keywords = set()
    for field in ['core_skills', 'domain_keywords', 'niche_tech_stack']:
        for kw in jd_data.get(field, []):
            jd_keywords.add(kw.lower().strip())
    for word in jd_data.get('role_title', '').lower().split():
        if word not in ('senior', 'junior', 'lead', 'the', 'a', 'an', 'of', 'at', 'for', 'and', 'in'):
            jd_keywords.add(word)
    for kw in (extra_keywords or []):
        if kw:
            jd_keywords.add(kw.lower().strip())

    ice_keywords = {kw.lower().strip() for kw in (icebreaker_keywords or []) if kw}

    scored = []
    for role_entry in self.career_ledger.get('work_experience', []):
        for ach in role_entry.get('achievements', []):
            ach_kws = {kw.lower() for kw in ach.get('keywords_natural', [])}
            jd_hits = len(jd_keywords & ach_kws)
            ice_hits = len(ice_keywords & ach_kws)
            score = jd_hits + _ICEBREAKER_WEIGHT * ice_hits
            if score > 0:
                scored.append((score, role_entry.get('role', ''),
                               role_entry.get('company', ''), ach))
    # ... same for independent_projects ...
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored
```

Why `weight = 3` and not 10 or 100?
- `keywords_natural` entries are typically 3–6 per achievement; we don't want a single weak icebreaker hit to always trump 5 strong JD hits on a clearly role-relevant achievement.
- `3×` ensures one icebreaker hit beats up to 2 JD-only hits, but 3+ JD hits can still win on role-critical achievements (e.g. the JD is for a Python role and the icebreaker is about office culture — Python proof beats culture proof).
- Make it a module-level constant so it's easy to tune from one place. Don't env-gate it yet — wait until we have evidence we need to.

### 4.3 Thread icebreaker keywords from `best_signal_quote`

Update `_select_proof_point` signature and the caller in `_generate_email_two_layer`.

`email_generator.py:341`:
```python
def _select_proof_point(self, jd_data: dict, extra_keywords=None,
                        icebreaker_keywords=None) -> str:
    scored = self._scored_achievements(
        jd_data,
        extra_keywords=extra_keywords,
        icebreaker_keywords=icebreaker_keywords,
    )
    ...
```

`email_generator.py:815`:
```python
ice_kws = _extract_topic_keywords(bundle.best_signal_quote or "")
# Also pull from bundle.current_focus / inferred_challenge — they're phrased
# in the recipient's topical voice and reinforce the anchor.
ice_kws += _extract_topic_keywords(bundle.current_focus or "")
ice_kws += _extract_topic_keywords(bundle.inferred_challenge or "")

achievement = self._select_proof_point(
    jd_data,
    extra_keywords=list(bundle.topical_overlap_keywords),
    icebreaker_keywords=ice_kws,
)
```

Don't deduplicate across `best_signal_quote`, `current_focus`, `inferred_challenge` — repeated tokens legitimately reinforce the boost (the same word mentioned in two Layer 1 fields is likely topically central to the recipient).

---

## 5. Files & Line Numbers

| File | Change |
|---|---|
| `email_generator.py:313-339` | Rewrite `_scored_achievements` to accept `icebreaker_keywords` and apply `_ICEBREAKER_WEIGHT`. |
| `email_generator.py:341-355` | Update `_select_proof_point` signature to pass it through. |
| `email_generator.py` (new) | Add `_STOP_WORDS`, `_extract_topic_keywords`, `_ICEBREAKER_WEIGHT` as module-level constants near other module constants (≈ line 180, above `_LAYER1_MODEL`). |
| `email_generator.py:813-822` | In `_generate_email_two_layer`, extract keywords from `bundle.best_signal_quote`, `bundle.current_focus`, `bundle.inferred_challenge` and pass as `icebreaker_keywords`. |
| `tests/test_email_drafter.py` | Add ~3 new tests (see §6). |

No changes to prompts, fallbacks, or any other module. This is scoped to the selection algorithm.

---

## 6. Test Plan

Add to `tests/test_email_drafter.py`. Use the existing `_make_generator()` fixture (it stubs the career ledger — inspect its current career_ledger contents before writing tests to see what achievements are available; if the fixture ledger is too small for this test, extend `_make_generator` or use a local patched ledger inline).

### 6.1 Icebreaker keyword extraction

```python
def test_extract_topic_keywords_filters_stop_words():
    from email_generator import _extract_topic_keywords
    kws = _extract_topic_keywords("We just shipped an agent framework that lets customers spin up a dedicated agent per document type.")
    assert "agent" in kws
    assert "framework" in kws
    assert "document" in kws
    assert "we" not in kws
    assert "just" not in kws
    assert "an" not in kws


def test_extract_topic_keywords_empty_input():
    from email_generator import _extract_topic_keywords
    assert _extract_topic_keywords("") == []
    assert _extract_topic_keywords(None) == []


def test_extract_topic_keywords_cap():
    from email_generator import _extract_topic_keywords
    text = " ".join(f"word{i}" for i in range(20))
    assert len(_extract_topic_keywords(text, max_kws=5)) == 5
```

### 6.2 Weighted scoring tips the pick

Construct a ledger with two achievements, a JD that tied them, and an icebreaker that only hits one:

```python
def test_select_proof_point_icebreaker_tips_between_tied_achievements(monkeypatch):
    gen = _make_generator()
    gen.career_ledger = {
        "work_experience": [{
            "role": "Engineer", "company": "Acme",
            "achievements": [
                {"action": "Built a LangGraph agent for post-sales onboarding.",
                 "keywords_natural": ["langgraph", "agent", "post-sales"]},
                {"action": "Ran a TikTok campaign to 200 beta users.",
                 "keywords_natural": ["tiktok", "campaign", "beta-users"]},
            ],
        }],
        "independent_projects": [],
    }
    jd = {"core_skills": ["post-sales"], "domain_keywords": ["campaign"],
          "niche_tech_stack": [], "role_title": "Solutions Engineer"}
    # With no icebreaker, both score 1 (post-sales for #1, campaign for #2).
    # Icebreaker mentions "agent" → boosts #1 by 3 → #1 wins.
    proof = gen._select_proof_point(jd, icebreaker_keywords=["agent"])
    assert "LangGraph agent" in proof
    assert "TikTok" not in proof


def test_select_proof_point_icebreaker_none_preserves_jd_ranking(monkeypatch):
    gen = _make_generator()
    # With icebreaker_keywords=None (or empty), behavior must match pre-change ranking.
    # Construct a case where JD hits alone pick achievement #2.
    gen.career_ledger = {
        "work_experience": [{
            "role": "Engineer", "company": "Acme",
            "achievements": [
                {"action": "Built X.", "keywords_natural": ["niche-thing"]},
                {"action": "Built Y.", "keywords_natural": ["python", "sql", "api"]},
            ],
        }],
        "independent_projects": [],
    }
    jd = {"core_skills": ["Python", "SQL", "API"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    proof = gen._select_proof_point(jd, icebreaker_keywords=None)
    assert "Y" in proof
```

### 6.3 Integration — two-layer orchestrator uses icebreaker keywords

Extend the existing `test_generate_email_two_layer_routes_hm_through_new_path` or add a new test that mocks Layer 1/2 AND observes `_select_proof_point` was called with a non-empty `icebreaker_keywords` arg sourced from `best_signal_quote`.

### 6.4 Regression

Run the full suite. Expected: **all 24+ existing tests still pass** — the new parameter defaults to `None`, so anything that didn't pass `icebreaker_keywords` (including the legacy single-layer path) keeps the old behavior exactly.

---

## 7. Validation Plan

After the code change lands:

1. **Unit**: `pytest tests/test_email_drafter.py tests/test_enrichment_gates.py -v` → all pass.
2. **Smoke with fixtures** (no LLM cost):
   ```
   python -c "
   from email_generator import EmailGenerator, _extract_topic_keywords
   gen = EmailGenerator()
   kws = _extract_topic_keywords('We shipped an agent framework for documents')
   print('ice_kws:', kws)
   jd = {'core_skills': ['SQL','Python'], 'domain_keywords': ['B2B SaaS'], 'niche_tech_stack': [], 'role_title': 'Solutions Engineer'}
   print(gen._select_proof_point(jd, icebreaker_keywords=kws))
   "
   ```
3. **Full E2E** (costs tokens):
   ```
   HM_ONLY=1 MAX_PER_PERSONA=20 MAX_TOTAL=20 python main.py
   ```
   Compare the 2026-04-19 baseline drafts (Randy/Natalie proof lines locked onto the "200 beta users" achievement regardless of icebreaker) against new output. **Look specifically for:** does Randy's proof line now pick an achievement topical to earnings / pricing / launch narratives instead of generic beta-users? Does Zheng's still pick a power-electronics-adjacent achievement?
4. **Manual eyeball** of 5+ drafts in Gmail. Ask: does the proof line share vocabulary with the icebreaker? If not, tune `_ICEBREAKER_WEIGHT` up to 4 or 5 and re-run.

---

## 8. Edge Cases & Gotchas

- **Fallback bundles** — when Layer 1 fails and returns a deterministic fallback, `best_signal_quote` may be empty or generic ("Role and company"). `_extract_topic_keywords("")` returns `[]`, which short-circuits the weighted boost and lets JD matching decide. This is correct — don't try to paper over it.
- **Ledger with no tag overlap** — if an achievement's `keywords_natural` doesn't overlap *anything* in JD+icebreaker, score stays 0 and it won't be selected. Existing fallback (first achievement in first role) still kicks in. Keep it.
- **Career ledger is personal data** — `career_ledger.yaml` belongs to the user. Don't edit tags there to make tests pass. Use patched ledgers inside tests (`gen.career_ledger = {...}`) as shown in §6.2.
- **`bundle.topical_overlap_keywords` is still passed as `extra_keywords`** — that list is pre-computed by Layer 1 as the *intersection* of JD and recipient topics. It stays in the **unweighted** JD bag because it represents JD-style keywords that happened to align. Do not also add it to `icebreaker_keywords` — that double-counts.
- **The legacy single-layer path** (`generate_icebreaker` → `_assemble_email`, serving `senior_ic` / `bridge_contact` / `bc_alumni` / demoted HMs) never passes `icebreaker_keywords`. That's fine — that path is not being redesigned in this handoff.

---

## 9. Out of Scope for This Handoff

- Adding an **explicit intent line** to the email body (separate medium-priority fix).
- Extending the two-layer path to **demoted HMs** (separate decision).
- Extending `[split]` log to include **post title excerpts** (separate small fix).
- Any prompt changes to Layer 1 or Layer 2.
- Any change to how `bundle.best_signal_quote` is *produced* by Layer 1.

---

## 10. Suggested Commit Boundary

One commit, one scope:

```
feat(email-drafter): weight icebreaker keywords in career-ledger selection

- Add _extract_topic_keywords + _STOP_WORDS + _ICEBREAKER_WEIGHT=3.
- _scored_achievements now accepts icebreaker_keywords and applies
  a 3x weight to overlaps vs. 1x for JD keywords.
- _select_proof_point threads the new arg through.
- _generate_email_two_layer extracts keywords from bundle's
  best_signal_quote, current_focus, and inferred_challenge.
- Legacy single-layer path unchanged (icebreaker_keywords=None).
- 3 new tests + regression on existing 24.
```

---

## 11. Reading Order for the Next Agent

1. This handoff.
2. `docs/superpowers/plans/2026-04-17-two-layer-email-drafter.md` §7 "Proof-point selection" (gives the historical reasoning for keyword-intersection scoring).
3. `email_generator.py:313-380` (current implementation).
4. `email_generator.py:810-825` (current `_generate_email_two_layer` — where the new call site lives).
5. `tests/test_email_drafter.py` — look for `test_select_proof_point_uses_bundle_keywords` (the existing test that already covers `topical_overlap_keywords` plumbing — pattern-match your new tests on it).
6. `career_ledger.yaml` — skim `work_experience[].achievements[].keywords_natural` to understand the tag vocabulary the weighted match will hit.

Then apply the §4 design, add §6 tests, run §7 validation, commit.
