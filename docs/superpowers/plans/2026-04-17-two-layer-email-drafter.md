# Two-Layer Email Drafter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a two-layer LLM email drafter for `hiring_manager` and `recruiter` personas: a summarizer that emits a ranked signal bundle, then a slot-based writer constrained by granular per-persona prompts and shared voice rules.

**Architecture:** New code lives alongside today's single-layer path — `generate_email` dispatches HM/recruiter to the two-layer path, all other personas stay on the existing single-layer path unchanged. Active-hiring detection happens during enrichment (pure function, no LLM), so the drafter just reads `contact["active_hiring_signal"]`.

**Tech Stack:** Python 3, Pydantic v2 (structured output), OpenAI SDK, existing `career_ledger.yaml` + `user_profile.json`, pytest.

**Spec:** `docs/superpowers/specs/2026-04-17-two-layer-email-drafter-design.md`

---

## File Structure

**Modified:**
- `enrichment_gates.py` — add `_HIRING_SIGNAL_PATTERN`, `detect_active_hiring_signal`.
- `enrichment_router.py` — in `_enrich_split`, call the detector after posts; in `enrich_contacts`, promote the two new fields onto the contact dict.
- `email_generator.py` — add 4 schemas, prompt constants, `summarize_recipient`, `compose_email`, `_pick_flavor`, `_render_email_from_slots`, `_enforce_slot_lengths`, `_scan_banned_phrases`, `_generate_email_two_layer`. Dispatcher change in `generate_email`. Old single-layer code stays intact.
- `tests/test_enrichment_gates.py` — add `detect_active_hiring_signal` cases.

**Created:**
- `tests/test_email_drafter.py` — unit tests for schemas, routing, assembly, length, banned-phrase scan.
- `tests/fixtures/__init__.py` — empty package marker.
- `tests/fixtures/contact_hm_active_hiring.json` — HM with a hiring post.
- `tests/fixtures/contact_hm_standard.json` — HM without a hiring post.
- `tests/fixtures/contact_recruiter.json` — recruiter contact.
- `tests/manual/smoke_two_layer.py` — opt-in live LLM smoke run.

---

## Task 1: Schemas + shared constants

Add the four Pydantic schemas and module-level constants to `email_generator.py`. Add schema round-trip tests.

**Files:**
- Modify: `email_generator.py` — insert after existing constants near line 62
- Create: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing schema round-trip tests**

Create `tests/test_email_drafter.py`:
```python
from email_generator import (
    HiringSignal,
    RelevantExperience,
    RecipientInsightBundle,
    EmailDraft,
)


def test_hiring_signal_roundtrip_from_post():
    h = HiringSignal.model_validate({
        "role_mentioned": "Founding SE",
        "post_title_excerpt": "We're hiring a Founding Solutions Engineer...",
        "post_id": "7312345678901234567",
        "post_ts_iso": "2026-04-02T14:31:12+00:00",
    })
    assert h.role_mentioned == "Founding SE"


def test_hiring_signal_headline_source_allows_empties():
    h = HiringSignal.model_validate({
        "role_mentioned": "",
        "post_title_excerpt": "CEO — hiring engineers",
        "post_id": "",
        "post_ts_iso": "",
    })
    assert h.role_mentioned == ""
    assert h.post_id == ""


def test_recipient_insight_bundle_minimal():
    b = RecipientInsightBundle.model_validate({
        "best_signal": "role_and_company",
        "best_signal_quote": "works as CEO at Klarity",
        "best_signal_source": "fallback",
        "current_focus": "running Klarity",
        "inferred_challenge": "",
        "topical_overlap_keywords": [],
        "relevant_experience": [],
        "hiring_signal": None,
    })
    assert b.best_signal == "role_and_company"
    assert b.hiring_signal is None


def test_recipient_insight_bundle_rejects_unknown_signal():
    import pytest
    with pytest.raises(Exception):
        RecipientInsightBundle.model_validate({
            "best_signal": "made_up_signal",
            "best_signal_quote": "x",
            "best_signal_source": "x",
            "current_focus": "x",
            "inferred_challenge": "",
            "topical_overlap_keywords": [],
            "relevant_experience": [],
            "hiring_signal": None,
        })


def test_email_draft_roundtrip():
    d = EmailDraft.model_validate({
        "subject": "narrow agents at Klarity",
        "icebreaker": "Saw your post on agent-per-workflow vs monolithic LLMs.",
        "proof_line": "At Acme I built a LangGraph agent that cut TTV 21d to 6d.",
        "ask": "Would 15 minutes on narrow-agent eval be useful?",
    })
    assert d.subject.startswith("narrow")
```

- [ ] **Step 2: Run the tests to confirm they fail**

Run: `pytest tests/test_email_drafter.py -v`
Expected: FAIL with `ImportError: cannot import name 'HiringSignal' from 'email_generator'`.

- [ ] **Step 3: Add schemas + constants to `email_generator.py`**

Insert after line 62 (after `_SOURCE_PRIORITY`):

```python
from typing import List, Literal, Optional


# ─── Layer 1 / Layer 2 schemas (two-layer path: hiring_manager + recruiter) ──

class HiringSignal(BaseModel):
    role_mentioned: str = Field(default="", description='Role named in the hiring post, e.g. "Founding SE". Empty when source is headline.')
    post_title_excerpt: str = Field(description="Verbatim excerpt from the source, max 200 chars.", max_length=200)
    post_id: str = Field(default="", description='LinkedIn post id. "" when source is headline.')
    post_ts_iso: str = Field(default="", description='ISO timestamp of the post. "" when source is headline.')


class RelevantExperience(BaseModel):
    company: str
    title: str
    duration: str
    overlap_reason: str = Field(description="Why this entry overlaps with the JD, max 15 words.")


class RecipientInsightBundle(BaseModel):
    best_signal: Literal[
        "hiring_post",
        "post_insight",
        "company_news",
        "recipient_detail",
        "about_claim",
        "experience_overlap",
        "role_and_company",
    ]
    best_signal_quote: str = Field(description="Verbatim quote from the source, max 200 chars.", max_length=200)
    best_signal_source: str = Field(description='Provenance: "post:<id>" | "about" | "headline" | "web:recipient_detail" | "web:company_news" | "experience:<idx>" | "fallback".')
    current_focus: str = Field(description="What they care about now, max 25 words.")
    inferred_challenge: str = Field(default="", description='Specific problem they likely face, max 20 words. "" if nothing clear.')
    topical_overlap_keywords: List[str] = Field(default_factory=list, description="1-3 terms in both recipient content and JD. Lowercase.")
    relevant_experience: List[RelevantExperience] = Field(default_factory=list, description="0-2 entries from recipient.experience ranked by JD overlap.")
    hiring_signal: Optional[HiringSignal] = None


class EmailDraft(BaseModel):
    subject: str = Field(description="2-6 words, specific, no hype words.")
    icebreaker: str = Field(description="1-2 sentences, 20-35 words.")
    proof_line: str = Field(description="1 sentence, 20-35 words.")
    ask: str = Field(description="1-2 sentences, 15-25 words.")


# ─── Two-layer prompt configuration ─────────────────────────────────────────

# (min_words, max_words) per slot. Used by deterministic length enforcement.
_SLOT_BUDGETS = {
    "subject": (2, 6),
    "icebreaker": (20, 35),
    "proof_line": (20, 35),
    "ask": (15, 25),
}

# Additional banned phrases for the two-layer path (union with BANNED_PHRASES above).
_TWO_LAYER_BANNED_PHRASES = [
    "I came across your profile",
    "I'd love to be considered",
    "any roles that fit my background",
    "quick question",  # too generic on its own — flagged in combination checks only
]

# Shared voice/style rules appended to every Layer 2 system prompt.
_VOICE_RULES = """
Voice:
- Spartan and laconic. Short sentences. Cut adverbs. No padding clauses.
- Use company short-forms: "Klarity" not "Klarity AI Inc"; "Stripe" not "Stripe Inc".
- Use location short-forms: "San Fran" not "San Francisco Bay Area"; "NYC" not "New York, NY".
- Reference small, non-obvious specifics from their post/about — a particular
  phrase, framing, or decision they made. Never "love what you're building"
  or "love your take on X".
- Hedging is fine: "or at least I'm guessing that's why..." beats false certainty.
- Do not use any of these openers: "I came across your profile",
  "Hope this email finds you well", "I'd love to be considered for any roles".
""".strip()
```

- [ ] **Step 4: Run the schema tests, confirm they pass**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all 5 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add two-layer schemas and shared constants"
```

---

## Task 2: `detect_active_hiring_signal` pure function

New pure function in `enrichment_gates.py` that scans `post_items` + `headline` for hiring language.

**Files:**
- Modify: `enrichment_gates.py`
- Modify: `tests/test_enrichment_gates.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_enrichment_gates.py`:
```python
from enrichment_gates import detect_active_hiring_signal


def test_detect_hiring_signal_from_post_title():
    contact = {
        "post_items": [
            {"id": "7312345678901234567",
             "title": "We're hiring a Founding Solutions Engineer — DM me if you've shipped AI in B2B SaaS.",
             "ts_iso": "2026-04-02T14:31:12+00:00"},
        ],
        "headline": "CEO at Klarity",
    }
    result = detect_active_hiring_signal(contact)
    assert result is not None
    assert result["post_id"] == "7312345678901234567"
    assert result["source"] == "post"


def test_detect_hiring_signal_newest_post_wins():
    contact = {
        "post_items": [
            {"id": "1", "title": "now hiring a Staff MLE", "ts_iso": "2026-03-15T00:00:00+00:00"},
            {"id": "2", "title": "looking for an SE", "ts_iso": "2026-04-10T00:00:00+00:00"},
        ],
        "headline": "CEO",
    }
    result = detect_active_hiring_signal(contact)
    assert result["post_id"] == "2"


def test_detect_hiring_signal_headline_fallback():
    contact = {
        "post_items": [{"id": "1", "title": "Reflections on our Q1", "ts_iso": "2026-03-15T00:00:00+00:00"}],
        "headline": "CEO — we're hiring across GTM",
    }
    result = detect_active_hiring_signal(contact)
    assert result["source"] == "headline"
    assert result["post_id"] == ""
    assert result["post_ts_iso"] == ""


def test_detect_hiring_signal_false_positive_rejected():
    # "congrats to team on hiring" is hiring-adjacent but not first-person.
    contact = {
        "post_items": [{"id": "1", "title": "Big congrats to the team on hiring 10 new engineers this quarter!",
                        "ts_iso": "2026-04-01T00:00:00+00:00"}],
        "headline": "CEO at Klarity",
    }
    result = detect_active_hiring_signal(contact)
    assert result is None


def test_detect_hiring_signal_no_match_returns_none():
    contact = {
        "post_items": [{"id": "1", "title": "Shipped a new agent framework today", "ts_iso": "2026-04-01T00:00:00+00:00"}],
        "headline": "CEO at Klarity",
    }
    assert detect_active_hiring_signal(contact) is None


def test_detect_hiring_signal_empty_contact():
    assert detect_active_hiring_signal({}) is None
    assert detect_active_hiring_signal({"post_items": [], "headline": ""}) is None
```

- [ ] **Step 2: Run tests to confirm they fail**

Run: `pytest tests/test_enrichment_gates.py::test_detect_hiring_signal_from_post_title -v`
Expected: FAIL with `ImportError: cannot import name 'detect_active_hiring_signal'`.

- [ ] **Step 3: Implement the detector in `enrichment_gates.py`**

Append to `enrichment_gates.py` (imports already include `re`, `Dict`, `Optional`):

```python
_HIRING_SIGNAL_PATTERN = re.compile(
    r"\b("
    r"we'?re\s+hiring"
    r"|now\s+hiring"
    r"|i'?m\s+hiring"
    r"|join\s+(?:our|my|the)\s+team"
    r"|open\s+role"
    r"|apply\s+(?:here|now)"
    r"|looking\s+for\s+(?:a|an)\s+\w+"
    r"|seeking\s+(?:a|an)\s+\w+"
    r"|come\s+work\s+with"
    r"|DM\s+me\s+if"
    r")\b",
    re.IGNORECASE,
)


def detect_active_hiring_signal(contact: Dict) -> Optional[Dict]:
    """Scan post_items and headline for first-person hiring language.

    Returns {post_id, post_title_excerpt, post_ts_iso, source} or None.
    Post matches take priority; among posts the newest by ts_iso wins.
    Headline fallback only when no post matches.
    """
    post_matches = []
    for item in (contact.get("post_items") or []):
        title = item.get("title") or ""
        if _HIRING_SIGNAL_PATTERN.search(title):
            post_matches.append(item)

    if post_matches:
        post_matches.sort(key=lambda x: x.get("ts_iso", ""), reverse=True)
        winner = post_matches[0]
        return {
            "post_id": str(winner.get("id") or ""),
            "post_title_excerpt": (winner.get("title") or "")[:200],
            "post_ts_iso": winner.get("ts_iso") or "",
            "source": "post",
        }

    headline = contact.get("headline") or ""
    if headline and _HIRING_SIGNAL_PATTERN.search(headline):
        return {
            "post_id": "",
            "post_title_excerpt": headline[:200],
            "post_ts_iso": "",
            "source": "headline",
        }

    return None
```

- [ ] **Step 4: Run all gate tests, confirm they pass**

Run: `pytest tests/test_enrichment_gates.py -v`
Expected: all previous tests PASS + 6 new tests PASS.

- [ ] **Step 5: Commit**

```bash
git add enrichment_gates.py tests/test_enrichment_gates.py
git commit -m "feat(enrichment): add detect_active_hiring_signal pure function"
```

---

## Task 3: Wire detector into enrichment pipeline

Call `detect_active_hiring_signal` inside `_enrich_split`, store result on `merged`, and promote onto the contact dict in `enrich_contacts`.

**Files:**
- Modify: `enrichment_router.py:405-522`

- [ ] **Step 1: Update `_enrich_split` to call the detector**

In `enrichment_router.py`, find the import line:
```python
from enrichment_gates import gate_company_match, gate_bc_alumni, gate_hm_seniority
```
Change to:
```python
from enrichment_gates import (
    gate_company_match,
    gate_bc_alumni,
    gate_hm_seniority,
    detect_active_hiring_signal,
)
```

Then in `_enrich_split`, find this block (currently near line 446-456):
```python
        # Step 3: BrightData posts (optional)
        if os.getenv("ENABLE_POSTS_ENRICHMENT", "true").lower() == "true":
            posts = self._brightdata_route.fetch_posts(contact)
            if posts:
                merged["recent_activity"] = posts.get("recent_activity", "")
                merged["post_items"] = posts.get("post_items", [])
            else:
                merged["recent_activity"] = ""
                merged["post_items"] = []
        else:
            merged["recent_activity"] = ""
            merged["post_items"] = []

        return merged, "split"
```

Replace with:
```python
        # Step 3: BrightData posts (optional)
        if os.getenv("ENABLE_POSTS_ENRICHMENT", "true").lower() == "true":
            posts = self._brightdata_route.fetch_posts(contact)
            if posts:
                merged["recent_activity"] = posts.get("recent_activity", "")
                merged["post_items"] = posts.get("post_items", [])
            else:
                merged["recent_activity"] = ""
                merged["post_items"] = []
        else:
            merged["recent_activity"] = ""
            merged["post_items"] = []

        # Step 4: Active-hiring signal detection (pure, cheap).
        signal = detect_active_hiring_signal(merged)
        merged["active_hiring_signal"] = signal is not None
        merged["hiring_signal_post"] = signal or {}

        return merged, "split"
```

- [ ] **Step 2: Promote the two new fields in `enrich_contacts`**

In the same file, find the block near line 507-508:
```python
            contact["post_items"] = result.get("post_items", [])
            contact["seniority_signals"] = result.get("seniority_signals", [])
```

Add two more lines right after:
```python
            contact["post_items"] = result.get("post_items", [])
            contact["seniority_signals"] = result.get("seniority_signals", [])
            contact["active_hiring_signal"] = result.get("active_hiring_signal", False)
            contact["hiring_signal_post"] = result.get("hiring_signal_post", {})
```

- [ ] **Step 3: Run all existing tests to confirm no regressions**

Run: `pytest tests/test_enrichment_gates.py tests/test_hm_discovery.py -v`
Expected: all pre-existing tests still PASS.

- [ ] **Step 4: Commit**

```bash
git add enrichment_router.py
git commit -m "feat(enrichment): wire detect_active_hiring_signal into split pipeline"
```

---

## Task 4: `_pick_flavor` routing function

Pure function that chooses `"standard"` vs. `"active_hiring"` based on persona, hiring signal, and demotion status.

**Files:**
- Modify: `email_generator.py`
- Modify: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_email_drafter.py`:
```python
from email_generator import _pick_flavor


def test_pick_flavor_hm_active_hiring():
    contact = {"persona": "hiring_manager", "active_hiring_signal": True}
    assert _pick_flavor(contact) == "active_hiring"


def test_pick_flavor_hm_no_signal():
    contact = {"persona": "hiring_manager", "active_hiring_signal": False}
    assert _pick_flavor(contact) == "standard"


def test_pick_flavor_hm_demoted_with_signal_still_standard():
    contact = {"persona": "hiring_manager", "active_hiring_signal": True,
               "_demoted_from": "hiring_manager"}
    assert _pick_flavor(contact) == "standard"


def test_pick_flavor_recruiter_ignores_signal():
    contact = {"persona": "recruiter", "active_hiring_signal": True}
    assert _pick_flavor(contact) == "standard"


def test_pick_flavor_missing_fields_default_standard():
    assert _pick_flavor({"persona": "hiring_manager"}) == "standard"
    assert _pick_flavor({}) == "standard"
```

- [ ] **Step 2: Run tests to confirm they fail**

Run: `pytest tests/test_email_drafter.py::test_pick_flavor_hm_active_hiring -v`
Expected: FAIL with `ImportError`.

- [ ] **Step 3: Add `_pick_flavor` to `email_generator.py`**

Insert after the `_VOICE_RULES` constant:

```python
def _pick_flavor(contact: dict) -> str:
    """Route to 'standard' or 'active_hiring' per spec §6.3.

    active_hiring is reserved for non-demoted hiring_manager contacts
    with a detected hiring post. Recruiters always get 'standard'.
    """
    persona = contact.get("persona")
    if (
        persona == "hiring_manager"
        and bool(contact.get("active_hiring_signal"))
        and not contact.get("_demoted_from")
    ):
        return "active_hiring"
    return "standard"
```

- [ ] **Step 4: Run, confirm tests pass**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all 10 tests PASS (5 schemas + 5 flavor).

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add _pick_flavor routing function"
```

---

## Task 5: Layer 1 — `summarize_recipient` (with deterministic fallback)

Add `_LAYER1_SYSTEM_PROMPT` and `summarize_recipient` method. Write unit tests for the deterministic fallback path (no LLM).

**Files:**
- Modify: `email_generator.py`
- Modify: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing tests for the fallback path**

Append to `tests/test_email_drafter.py`:
```python
from unittest.mock import patch
from email_generator import EmailGenerator, RecipientInsightBundle


def _make_generator():
    # EmailGenerator expects user_profile.json + career_ledger.yaml in repo root.
    return EmailGenerator()


def test_summarize_recipient_fallback_on_double_parse_failure():
    gen = _make_generator()
    contact = {
        "headline": "CEO at Klarity",
        "current_title": "CEO",
        "enriched_company": "Klarity",
        "about": "",
        "post_items": [],
        "experience": [],
        "active_hiring_signal": False,
        "hiring_signal_post": {},
    }
    jd_data = {"role_title": "SE", "strategic_goal": "", "core_skills": [], "domain_keywords": []}

    # Force both LLM attempts to raise — fallback bundle should return.
    with patch("email_generator._call_layer1_llm", side_effect=Exception("parse fail")):
        bundle = gen.summarize_recipient(contact, jd_data, research_brief={})

    assert isinstance(bundle, RecipientInsightBundle)
    assert bundle.best_signal == "role_and_company"
    assert "CEO" in bundle.best_signal_quote and "Klarity" in bundle.best_signal_quote
    assert bundle.best_signal_source == "fallback"
    assert bundle.hiring_signal is None


def test_summarize_recipient_fallback_preserves_hiring_signal():
    gen = _make_generator()
    contact = {
        "headline": "CEO at Klarity",
        "current_title": "CEO",
        "enriched_company": "Klarity",
        "about": "",
        "post_items": [],
        "experience": [],
        "active_hiring_signal": True,
        "hiring_signal_post": {
            "post_id": "123",
            "post_title_excerpt": "We're hiring a Founding SE",
            "post_ts_iso": "2026-04-01T00:00:00+00:00",
            "source": "post",
        },
    }
    jd_data = {"role_title": "SE", "strategic_goal": "", "core_skills": [], "domain_keywords": []}

    with patch("email_generator._call_layer1_llm", side_effect=Exception("parse fail")):
        bundle = gen.summarize_recipient(contact, jd_data, research_brief={})

    # Even in fallback, hiring_signal must be populated if the flag is set.
    assert bundle.hiring_signal is not None
    assert bundle.hiring_signal.post_id == "123"
```

- [ ] **Step 2: Run the tests to confirm they fail**

Run: `pytest tests/test_email_drafter.py::test_summarize_recipient_fallback_on_double_parse_failure -v`
Expected: FAIL with `AttributeError: 'EmailGenerator' object has no attribute 'summarize_recipient'`.

- [ ] **Step 3: Add the Layer 1 system prompt and implementation**

Append the prompt constant after `_VOICE_RULES`:

```python
_LAYER1_SYSTEM_PROMPT = """You are a signal-ranker for cold networking emails. Read a recipient's LinkedIn profile + posts + web research brief and output a RecipientInsightBundle (strict JSON matching the schema).

Ranking cascade — pick `best_signal` using strict priority (highest → lowest):
1. "hiring_post" — ONLY if active_hiring_signal is True AND persona is hiring_manager. Quote from the flagged post.
2. "post_insight" — a non-hiring post with substantive content (idea, claim, framing, decision, take).
3. "company_news" — a recent 2024-2026 company event from the research brief.
4. "recipient_detail" — a person-specific fact from the research brief (article, talk, project they led).
5. "about_claim" — a specific claim from the recipient's `about` (NOT the headline).
6. "experience_overlap" — a past role of theirs that overlaps with the JD.
7. "role_and_company" — LAST RESORT. Always available.

Rules:
- Never output best_signal="none". One of the 7 above is always picked.
- `best_signal_quote` MUST be a verbatim substring of the source, max 200 chars.
- `best_signal_source` encodes provenance: "post:<id>", "about", "headline", "web:recipient_detail", "web:company_news", "experience:<idx>", or "fallback".
- `current_focus`: max 25 words, what they care about now.
- `inferred_challenge`: max 20 words. "" if nothing clear.
- `topical_overlap_keywords`: 1-3 lowercase terms present in BOTH recipient content AND JD.
- `relevant_experience`: 0-2 entries from recipient.experience. `overlap_reason` max 15 words.
- `hiring_signal`: populate when the flag is set; extract `role_mentioned` from post title.

Never fabricate. Never paraphrase in `best_signal_quote`."""


_LAYER1_MODEL = os.getenv("LAYER1_MODEL", "gpt-4o")


def _call_layer1_llm(system_prompt: str, user_prompt: str) -> RecipientInsightBundle:
    """Thin wrapper so tests can monkeypatch."""
    response = client.beta.chat.completions.parse(
        model=_LAYER1_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format=RecipientInsightBundle,
        temperature=0.3,
    )
    return response.choices[0].message.parsed
```

Then add the method to `EmailGenerator` (insert after `_select_proof_point`, before `_build_recipient_context`):

```python
    # ─── Layer 1 (two-layer path) ───────────────────────────────────────────
    def summarize_recipient(self, contact: dict, jd_data: dict, research_brief: dict) -> RecipientInsightBundle:
        """Emit a RecipientInsightBundle for a contact.

        Retries once on LLM/parse failure. On second failure, returns a
        deterministic fallback bundle so the pipeline never drops the contact.
        """
        user_prompt = self._build_layer1_user_prompt(contact, jd_data, research_brief)

        for attempt in (1, 2):
            try:
                return _call_layer1_llm(_LAYER1_SYSTEM_PROMPT, user_prompt)
            except Exception as e:
                if attempt == 2:
                    print(f"   [Layer1] giving up after retry: {e}")
                    break
                print(f"   [Layer1] retry after: {e}")

        return self._fallback_bundle(contact)

    def _build_layer1_user_prompt(self, contact: dict, jd_data: dict, research_brief: dict) -> str:
        lines = [
            f"Recipient: {contact.get('first_name','')} {contact.get('last_name','')}".rstrip(),
            f"Current title: {contact.get('enriched_title') or contact.get('current_title','')}",
            f"Current company: {contact.get('enriched_company') or contact.get('current_company','')}",
            f"Headline: {contact.get('headline','')}",
            "",
            "About:",
            contact.get("about") or "(none)",
            "",
            "Experience (up to 3 most recent):",
        ]
        for i, e in enumerate((contact.get("experience") or [])[:3]):
            lines.append(f"  [{i}] {e.get('title','')} at {e.get('company','')} — {e.get('duration','')}")
            if e.get("description"):
                lines.append(f"      {e['description'][:200]}")
        lines += [
            "",
            "Recent posts (title | ts_iso | interaction):",
        ]
        for p in contact.get("post_items") or []:
            lines.append(f"  - id={p.get('id','')}  ts={p.get('ts_iso','')}  interaction={p.get('interaction','')}")
            lines.append(f"    {(p.get('title') or '')[:400]}")
        lines += [
            "",
            f"Web research — recipient_detail: {research_brief.get('recipient_detail','') or '(none)'}",
            f"Web research — company_news: {research_brief.get('company_news','') or '(none)'}",
            "",
            f"Target role (JD): {jd_data.get('role_title','')}",
            f"Strategic goal: {jd_data.get('strategic_goal','')}",
            f"Core skills: {', '.join(jd_data.get('core_skills') or [])}",
            f"Domain keywords: {', '.join(jd_data.get('domain_keywords') or [])}",
            f"Team keyword: {jd_data.get('team_keyword','')}",
            "",
            f"active_hiring_signal: {bool(contact.get('active_hiring_signal'))}",
            f"hiring_signal_post: {json.dumps(contact.get('hiring_signal_post') or {}, ensure_ascii=False)}",
            f"Persona: {contact.get('persona','')}",
        ]
        return "\n".join(lines)

    def _fallback_bundle(self, contact: dict) -> RecipientInsightBundle:
        title = contact.get("enriched_title") or contact.get("current_title") or "a role"
        company = contact.get("enriched_company") or contact.get("current_company") or "their company"
        focus = contact.get("headline") or f"{title} at {company}"

        hiring_signal = None
        hp = contact.get("hiring_signal_post") or {}
        if contact.get("active_hiring_signal") and hp:
            hiring_signal = HiringSignal(
                role_mentioned="",
                post_title_excerpt=(hp.get("post_title_excerpt") or "")[:200],
                post_id=hp.get("post_id") or "",
                post_ts_iso=hp.get("post_ts_iso") or "",
            )

        return RecipientInsightBundle(
            best_signal="role_and_company",
            best_signal_quote=f"works as {title} at {company}"[:200],
            best_signal_source="fallback",
            current_focus=" ".join(focus.split()[:25]),
            inferred_challenge="",
            topical_overlap_keywords=[],
            relevant_experience=[],
            hiring_signal=hiring_signal,
        )
```

- [ ] **Step 4: Run tests, confirm pass**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all tests PASS (12 total).

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add Layer 1 summarize_recipient with deterministic fallback"
```

---

## Task 6: Layer 2 — `compose_email` (with deterministic fallback)

Add `_LAYER2_SYSTEM_PROMPTS` dict, `compose_email` method, deterministic fallback. Unit tests hit fallback.

**Files:**
- Modify: `email_generator.py`
- Modify: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing tests for fallback**

Append to `tests/test_email_drafter.py`:
```python
from email_generator import EmailDraft


def test_compose_email_fallback_standard_hm():
    gen = _make_generator()
    bundle = RecipientInsightBundle(
        best_signal="about_claim",
        best_signal_quote="We just shipped a new agent framework for finance teams.",
        best_signal_source="about",
        current_focus="scaling Klarity's agent framework across enterprise accounts",
        inferred_challenge="keeping agent eval cost low at scale",
        topical_overlap_keywords=["agent", "b2b saas"],
        relevant_experience=[],
        hiring_signal=None,
    )
    jd_data = {"role_title": "Founding Solutions Engineer", "strategic_goal": "own post-sales delivery"}
    achievement = "At Acme, I built a LangGraph agent that cut post-sales TTV from 21d to 6d."
    recipient = {"first_name": "Andrew", "enriched_company": "Klarity"}

    with patch("email_generator._call_layer2_llm", side_effect=Exception("parse fail")):
        draft = gen.compose_email(
            bundle=bundle,
            persona="hiring_manager",
            flavor="standard",
            jd_data=jd_data,
            achievement_text=achievement,
            recipient=recipient,
        )

    assert isinstance(draft, EmailDraft)
    # Fallback icebreaker should quote the bundle's best_signal_quote.
    assert "agent framework" in draft.icebreaker
    assert draft.proof_line == achievement
    assert "15 minutes" in draft.ask or "15-minute" in draft.ask


def test_compose_email_fallback_active_hiring():
    gen = _make_generator()
    hs = HiringSignal(
        role_mentioned="Founding SE",
        post_title_excerpt="We're hiring a Founding Solutions Engineer",
        post_id="123",
        post_ts_iso="2026-04-01T00:00:00+00:00",
    )
    bundle = RecipientInsightBundle(
        best_signal="hiring_post",
        best_signal_quote="We're hiring a Founding Solutions Engineer",
        best_signal_source="post:123",
        current_focus="hiring a Founding SE for post-sales",
        inferred_challenge="post-sales delivery at scale",
        topical_overlap_keywords=["post-sales"],
        relevant_experience=[],
        hiring_signal=hs,
    )
    recipient = {"first_name": "Andrew", "enriched_company": "Klarity"}
    jd = {"role_title": "Founding SE", "strategic_goal": "own post-sales"}

    with patch("email_generator._call_layer2_llm", side_effect=Exception("parse fail")):
        draft = gen.compose_email(
            bundle=bundle,
            persona="hiring_manager",
            flavor="active_hiring",
            jd_data=jd,
            achievement_text="At Acme, I cut TTV 21d to 6d.",
            recipient=recipient,
        )

    assert "before I apply" in draft.ask.lower()
```

- [ ] **Step 2: Confirm tests fail**

Run: `pytest tests/test_email_drafter.py::test_compose_email_fallback_standard_hm -v`
Expected: FAIL with `AttributeError: 'EmailGenerator' object has no attribute 'compose_email'`.

- [ ] **Step 3: Add Layer 2 prompts and method**

Append the prompt dict after `_LAYER1_SYSTEM_PROMPT`:

```python
_LAYER2_SYSTEM_PROMPTS = {
    "hiring_manager": {
        "standard": """You write cold networking emails from a candidate to a hiring manager at a target company. You are NOT writing a cover letter. One operator writing to another.

Hiring managers own the work, not the sourcing funnel. They respond to proof that the sender can do their work — not polished pitches. Treat them as a peer.

Output JSON with EXACTLY four slots:
- subject: 2-6 words. Specific. No hype/urgency words.
- icebreaker: 1-2 sentences, 20-35 words. MUST quote or closely paraphrase `bundle.best_signal_quote`. Anchor on the specific detail.
- proof_line: 1 sentence, 20-35 words. Use the provided achievement_text verbatim, tied to one topical_overlap_keyword.
- ask: 1-2 sentences, 15-25 words. Ask for a short conversation on a topic from current_focus or inferred_challenge. NEVER "any roles that fit my background" or "be considered for the role". Offer an email-only alternative.

Constraints:
- If best_signal is "role_and_company" (fallback), lean on their company + role specifics — do not invent detail.
- Do not restate the JD. Do not mention or attach a resume.
- No "just reaching out" / "hope you don't mind" / "quick question" stock openers.""",

        "active_hiring": """You write cold networking emails from a candidate to a hiring manager who has publicly posted about hiring a specific role. The recipient has given you a legitimate signal to reference — use it.

Output JSON with EXACTLY four slots:
- subject: 2-6 words. MUST reference the role being hired (from bundle.hiring_signal.role_mentioned). Reframe as a question or pre-application note. Examples: "Founding SE — one question before applying", "Staff MLE role — quick context".
- icebreaker: 1-2 sentences, 20-35 words. Must OPEN with a reference to the hiring post (e.g. "Saw your post about hiring..."), quote or paraphrase a specific line from bundle.hiring_signal.post_title_excerpt or bundle.best_signal_quote, and tie it to sender experience.
- proof_line: 1 sentence, 20-35 words. Use achievement_text verbatim. The achievement should read as directly relevant to the role they posted about.
- ask: 1-2 sentences, 15-25 words. MUST include the phrase "before I apply cold" or a close variant. Offer email-only alternative.

Constraints:
- Slightly more direct than standard flavor. They know you saw the post.
- Do not say "I would love to apply" or "I'd be a great fit". Show don't tell.
- One proof point, one metric.""",
    },

    "recruiter": {
        "standard": """You write cold networking emails from a candidate to an in-house recruiter at a target company. Recruiters run the sourcing funnel; they care about whether a candidate is (a) worth the hiring manager's time, (b) responsive, (c) clearly aligned with a live role.

Output JSON with EXACTLY four slots:
- subject: 2-6 words. Specific to role family + company. No vague "Opportunity" or "Interested in roles".
- icebreaker: 1-2 sentences, 20-35 words. Reference something specific about their work or a recent company signal (bundle.best_signal_quote). Keep it brief — recruiters skim.
- proof_line: 1 sentence, 20-35 words. Use achievement_text verbatim, mapped to the JD's role_title. Use one topical_overlap_keyword.
- ask: 1-2 sentences, 15-25 words. Ask whether the role family is open / growing / a fit. Asking "is this role still open?" is acceptable to a recruiter.

Constraints:
- More transactional voice than HM standard. Still concise.
- Do not try to bypass the recruiter (no "can you intro me to the HM?").
- Do not ask for resume review. Offer materials on request.""",
    },
}


_LAYER2_MODEL = os.getenv("LAYER2_MODEL", "gpt-4o")


def _call_layer2_llm(system_prompt: str, user_prompt: str) -> EmailDraft:
    """Thin wrapper so tests can monkeypatch."""
    response = client.beta.chat.completions.parse(
        model=_LAYER2_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format=EmailDraft,
        temperature=0.6,
    )
    return response.choices[0].message.parsed
```

Then add the `compose_email` method to `EmailGenerator` (after `summarize_recipient`):

```python
    # ─── Layer 2 (two-layer path) ───────────────────────────────────────────
    def compose_email(
        self,
        *,
        bundle: RecipientInsightBundle,
        persona: str,
        flavor: str,
        jd_data: dict,
        achievement_text: str,
        recipient: dict,
    ) -> EmailDraft:
        """Produce a 4-slot EmailDraft. Retries once on LLM failure, then
        falls back to a deterministic slot set so the pipeline never drops
        the contact."""
        system_prompt = (
            _LAYER2_SYSTEM_PROMPTS[persona][flavor].strip()
            + "\n\n"
            + _VOICE_RULES
        )
        user_prompt = self._build_layer2_user_prompt(bundle, persona, flavor, jd_data, achievement_text, recipient)

        for attempt in (1, 2):
            try:
                return _call_layer2_llm(system_prompt, user_prompt)
            except Exception as e:
                if attempt == 2:
                    print(f"   [Layer2] giving up after retry: {e}")
                    break
                print(f"   [Layer2] retry after: {e}")

        return self._fallback_draft(bundle, flavor, achievement_text)

    def _build_layer2_user_prompt(
        self,
        bundle: RecipientInsightBundle,
        persona: str,
        flavor: str,
        jd_data: dict,
        achievement_text: str,
        recipient: dict,
    ) -> str:
        return "\n".join([
            f"Persona: {persona}",
            f"Flavor: {flavor}",
            f"Recipient first name: {recipient.get('first_name','')}",
            f"Target company: {recipient.get('enriched_company','')}",
            "",
            "Bundle (Layer 1 output):",
            bundle.model_dump_json(indent=2),
            "",
            f"JD role title: {jd_data.get('role_title','')}",
            f"JD strategic goal: {jd_data.get('strategic_goal','')}",
            "",
            "Achievement to reference verbatim in proof_line:",
            achievement_text,
        ])

    def _fallback_draft(self, bundle: RecipientInsightBundle, flavor: str, achievement_text: str) -> EmailDraft:
        quote = bundle.best_signal_quote[:120]
        subject_words = " ".join(quote.split()[:4]) or "quick question"
        ask = (
            "Before I apply cold, would 15 minutes be useful? Happy to keep it to email."
            if flavor == "active_hiring"
            else "Would 15 minutes on this be useful? Happy to come with notes, not a pitch."
        )
        return EmailDraft(
            subject=subject_words[:60],
            icebreaker=f'Saw "{quote}" — resonated with what I\'ve been working on.',
            proof_line=achievement_text or "At a recent role I shipped work directly relevant here.",
            ask=ask,
        )
```

- [ ] **Step 4: Run tests**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all tests PASS (14 total).

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add Layer 2 compose_email with deterministic fallback"
```

---

## Task 7: Accept `topical_overlap_keywords` in `_select_proof_point`

Backward-compatible change: add optional `extra_keywords` param that unions with JD-derived keywords before scoring.

**Files:**
- Modify: `email_generator.py:122-158`
- Modify: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing test**

Append to `tests/test_email_drafter.py`:
```python
def test_select_proof_point_uses_bundle_keywords(monkeypatch):
    gen = _make_generator()
    # Stub career ledger so the assertion is deterministic.
    gen.career_ledger = {
        "work_experience": [
            {"role": "SE", "company": "Acme",
             "achievements": [
                 {"action": "I built a LangGraph agent that cut post-sales TTV 21d to 6d.",
                  "keywords_natural": ["langgraph", "agent", "b2b saas"]},
                 {"action": "I wrote a marketing email.",
                  "keywords_natural": ["copywriting"]},
             ]},
        ],
        "independent_projects": [],
    }
    jd = {"role_title": "SE", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []}
    # Without keyword hint: no JD keywords match either achievement, falls back to first.
    # With bundle keywords ["agent"], the first achievement should rank highest.
    result = gen._select_proof_point(jd, extra_keywords=["agent"])
    assert "LangGraph" in result
```

- [ ] **Step 2: Confirm it fails**

Run: `pytest tests/test_email_drafter.py::test_select_proof_point_uses_bundle_keywords -v`
Expected: FAIL with `TypeError: _select_proof_point() got an unexpected keyword argument 'extra_keywords'`.

- [ ] **Step 3: Extend `_scored_achievements` and `_select_proof_point`**

Replace the existing `_scored_achievements` (currently at line 97-120) with:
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
                score = len(jd_keywords & set(keywords))
                if score > 0:
                    scored.append((score, role_entry.get('role', ''), role_entry.get('company', ''), ach))
        for proj in self.career_ledger.get('independent_projects', []):
            for ach in proj.get('achievements', []):
                keywords = [kw.lower() for kw in ach.get('keywords_natural', [])]
                score = len(jd_keywords & set(keywords))
                if score > 0:
                    scored.append((score, proj.get('project_name', ''), 'Independent', ach))
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored
```

Replace `_select_proof_point` signature (line 122):
```python
    def _select_proof_point(self, jd_data: dict, extra_keywords=None) -> str:
```
And the first line of its body (the call to `_scored_achievements`):
```python
        scored = self._scored_achievements(jd_data, extra_keywords=extra_keywords)
```

- [ ] **Step 4: Run tests**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): thread bundle keywords into _select_proof_point"
```

---

## Task 8: `_render_email_from_slots` — deterministic assembly

New method on `EmailGenerator` that stitches `{greeting, icebreaker, proof_line, ask, signature}`. No persona branching.

**Files:**
- Modify: `email_generator.py`
- Modify: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing test**

Append to `tests/test_email_drafter.py`:
```python
def test_render_email_from_slots_basic():
    gen = _make_generator()
    draft = EmailDraft(
        subject="narrow agents at Klarity",
        icebreaker="Saw your post on agent-per-workflow vs monolithic LLMs.",
        proof_line="At Acme I built a LangGraph agent that cut TTV 21d to 6d.",
        ask="Would 15 minutes on narrow-agent eval be useful?",
    )
    recipient = {"first_name": "Andrew"}
    out = gen._render_email_from_slots(draft, recipient)
    assert out["subject"] == "narrow agents at Klarity"
    assert out["body"].startswith("Hi Andrew,")
    # Slot order: icebreaker, proof_line, ask, signature.
    ice_at = out["body"].index(draft.icebreaker)
    proof_at = out["body"].index(draft.proof_line)
    ask_at = out["body"].index(draft.ask)
    assert ice_at < proof_at < ask_at


def test_render_email_invalid_first_name_falls_back_to_there():
    gen = _make_generator()
    draft = EmailDraft(
        subject="x y",
        icebreaker="a b c d e f g h i j k l m n o p q r s t.",
        proof_line="a b c d e f g h i j k l m n o p q r s t.",
        ask="a b c d e f g h i j k l m n o.",
    )
    out = gen._render_email_from_slots(draft, {"first_name": "Recruiter"})
    assert out["body"].startswith("Hi There,")
```

- [ ] **Step 2: Confirm failure**

Run: `pytest tests/test_email_drafter.py::test_render_email_from_slots_basic -v`
Expected: FAIL with `AttributeError`.

- [ ] **Step 3: Implement `_render_email_from_slots`**

Add this method to `EmailGenerator` (after `_fallback_draft`):

```python
    def _render_email_from_slots(self, draft: EmailDraft, recipient: dict) -> dict:
        """Stitch {greeting, slots, signature}. No persona branching — all
        per-persona variance lives in the Layer 2 prompts."""
        user_name = self.user_profile.get('name', '')
        linkedin = self.user_profile.get('linkedin_url', '')

        first_name = recipient.get('first_name', 'There') or 'There'
        if first_name.lower() in _INVALID_FIRST_NAMES:
            first_name = 'There'

        signature = f"Best,\n{user_name}\n{linkedin}".rstrip()

        body = (
            f"Hi {first_name},\n\n"
            f"{draft.icebreaker}\n\n"
            f"{draft.proof_line}\n\n"
            f"{draft.ask}\n\n"
            f"{signature}"
        )
        return {"subject": draft.subject, "body": body}
```

- [ ] **Step 4: Run tests**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add _render_email_from_slots assembler"
```

---

## Task 9: `_enforce_slot_lengths` — deterministic length trim

Trim `proof_line` first, then `icebreaker`. Never trim `ask` (carries the persona-specific CTA).

**Files:**
- Modify: `email_generator.py`
- Modify: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_email_drafter.py`:
```python
def test_enforce_slot_lengths_trims_proof_first():
    gen = _make_generator()
    # Build a draft whose TOTAL word count (ice + proof + ask + greeting "Hi X,") is > 150.
    long_text = " ".join(["word"] * 60)  # 60 words each
    draft = EmailDraft(
        subject="x y",
        icebreaker=long_text,
        proof_line=long_text,
        ask="Would 15 minutes on this be useful?",  # 8 words, must stay intact
    )
    out = gen._enforce_slot_lengths(draft)
    # proof_line trimmed to 25 words max; icebreaker may or may not be trimmed.
    assert len(out.proof_line.split()) <= 25
    # ask must not change.
    assert out.ask == draft.ask


def test_enforce_slot_lengths_trims_icebreaker_if_still_over():
    gen = _make_generator()
    long_text = " ".join(["word"] * 200)
    draft = EmailDraft(
        subject="x y",
        icebreaker=long_text,
        proof_line=long_text,
        ask="Would 15 minutes on this be useful?",
    )
    out = gen._enforce_slot_lengths(draft)
    assert len(out.proof_line.split()) <= 25
    assert len(out.icebreaker.split()) <= 20
    assert out.ask == draft.ask


def test_enforce_slot_lengths_under_budget_unchanged():
    gen = _make_generator()
    draft = EmailDraft(
        subject="x y",
        icebreaker="a b c d e f g h i j k l m n o p q r s t u v w x y.",  # 26 words -> under 35
        proof_line="a b c d e f g h i j k l m n o p q r s t.",  # 20 words
        ask="Would 15 minutes on this be useful?",
    )
    out = gen._enforce_slot_lengths(draft)
    assert out.icebreaker == draft.icebreaker
    assert out.proof_line == draft.proof_line
```

- [ ] **Step 2: Confirm failure**

Run: `pytest tests/test_email_drafter.py::test_enforce_slot_lengths_trims_proof_first -v`
Expected: FAIL with `AttributeError`.

- [ ] **Step 3: Implement `_enforce_slot_lengths`**

Add method to `EmailGenerator` (after `_render_email_from_slots`):

```python
    def _enforce_slot_lengths(self, draft: EmailDraft) -> EmailDraft:
        """Target 75-150 words for ice + proof + ask. Trim proof_line to 25
        words first; if still over, trim icebreaker to 20. Never trim ask."""
        total = lambda d: len(d.icebreaker.split()) + len(d.proof_line.split()) + len(d.ask.split())
        ceiling = 150 - 2  # subtract "Hi {first},"

        if total(draft) <= ceiling:
            if total(draft) < 70:
                print(f"   [Layer2 QC] warning: weak_signal_email (body {total(draft)} words)")
            return draft

        def _trim_words(text: str, max_words: int) -> str:
            words = text.split()
            if len(words) <= max_words:
                return text
            cut = " ".join(words[:max_words]).rstrip(",;:")
            if not cut.endswith("."):
                cut += "."
            return cut

        draft = draft.model_copy(update={"proof_line": _trim_words(draft.proof_line, 25)})
        if total(draft) <= ceiling:
            return draft

        draft = draft.model_copy(update={"icebreaker": _trim_words(draft.icebreaker, 20)})
        return draft
```

- [ ] **Step 4: Run tests**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add _enforce_slot_lengths deterministic trimmer"
```

---

## Task 10: Banned-phrase post-check for slots

Scan slots for banned phrases; strip offending sentence; if that empties a slot, use fallback value.

**Files:**
- Modify: `email_generator.py`
- Modify: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_email_drafter.py`:
```python
def test_scan_banned_phrases_strips_offending_sentence():
    gen = _make_generator()
    draft = EmailDraft(
        subject="quick note",
        icebreaker="Hope this email finds you well. Saw your post on agent eval — sharp take.",
        proof_line="At Acme I cut TTV 21d to 6d.",
        ask="Would 15 minutes be useful?",
    )
    out = gen._scan_banned_phrases(draft)
    assert "hope this email finds you well" not in out.icebreaker.lower()
    assert "agent eval" in out.icebreaker


def test_scan_banned_phrases_empty_slot_gets_fallback():
    gen = _make_generator()
    draft = EmailDraft(
        subject="x y",
        icebreaker="Hope this email finds you well.",  # whole slot is a banned phrase
        proof_line="At Acme I cut TTV.",
        ask="Would 15 minutes on this be useful?",
    )
    out = gen._scan_banned_phrases(draft)
    # Stripping the only sentence empties the slot → pipeline supplies a minimal fallback icebreaker.
    assert len(out.icebreaker.strip()) > 0
```

- [ ] **Step 2: Confirm failure**

Run: `pytest tests/test_email_drafter.py::test_scan_banned_phrases_strips_offending_sentence -v`
Expected: FAIL with `AttributeError`.

- [ ] **Step 3: Implement `_scan_banned_phrases`**

Add to `EmailGenerator` (after `_enforce_slot_lengths`):

```python
    _ALL_BANNED_PHRASES = [p.lower() for p in BANNED_PHRASES] + [p.lower() for p in _TWO_LAYER_BANNED_PHRASES]

    def _scan_banned_phrases(self, draft: EmailDraft) -> EmailDraft:
        """Split each slot into sentences; drop any sentence containing a
        banned phrase. If a slot ends up empty, substitute a minimal fallback."""
        def _clean_slot(text: str, fallback: str) -> str:
            sentences = [s.strip() for s in _split_sentences(text) if s.strip()]
            kept = []
            for s in sentences:
                low = s.lower()
                if any(p in low for p in self._ALL_BANNED_PHRASES):
                    continue
                kept.append(s)
            out = " ".join(kept).strip()
            return out if out else fallback

        return draft.model_copy(update={
            "subject":    _clean_slot(draft.subject,    draft.subject or "quick note"),
            "icebreaker": _clean_slot(draft.icebreaker, "I caught something in your recent activity — resonated."),
            "proof_line": _clean_slot(draft.proof_line, draft.proof_line or "I've shipped directly relevant work recently."),
            "ask":        _clean_slot(draft.ask,        "Would 15 minutes on this be useful?"),
        })
```

Also add the `_split_sentences` helper at module level, before the `EmailGenerator` class (near `_trim`):
```python
def _split_sentences(text: str) -> list:
    """Split on '.', '!', '?'; keep the terminator on each sentence."""
    import re as _re
    parts = _re.split(r'(?<=[.!?])\s+', text or "")
    return [p for p in parts if p]
```

- [ ] **Step 4: Run tests**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add slot-level banned-phrase post-check"
```

---

## Task 11: `_generate_email_two_layer` orchestrator + wire into `generate_email`

New method that runs Layer 1 → `_pick_flavor` → `_select_proof_point` → Layer 2 → assemble → enforce → scan. Plus a minimal dispatcher change in `generate_email`.

**Files:**
- Modify: `email_generator.py:362-368`
- Modify: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing integration test with mocks on both LLM layers**

Append to `tests/test_email_drafter.py`:
```python
def test_generate_email_two_layer_routes_hm_through_new_path():
    gen = _make_generator()

    fake_bundle = RecipientInsightBundle(
        best_signal="post_insight",
        best_signal_quote="Agent-per-workflow beats monolithic LLMs for finance automation.",
        best_signal_source="post:7312",
        current_focus="scaling narrow agents for accounting teams",
        inferred_challenge="keeping eval cost low at scale",
        topical_overlap_keywords=["agent", "b2b saas"],
        relevant_experience=[],
        hiring_signal=None,
    )
    fake_draft = EmailDraft(
        subject="narrow agents at Klarity",
        icebreaker="Saw your post on agent-per-workflow vs monolithic LLMs — the narrow-wins point landed.",
        proof_line="At Acme I built a LangGraph agent that cut post-sales TTV from 21d to 6d.",
        ask="Would 15 minutes on narrow-agent eval be useful? Happy to keep it to email.",
    )

    contact = {
        "persona": "hiring_manager",
        "active_hiring_signal": False,
        "first_name": "Andrew", "last_name": "Antos",
        "enriched_company": "Klarity",
    }
    jd = {"role_title": "Founding SE", "strategic_goal": "own post-sales",
          "core_skills": [], "domain_keywords": [], "niche_tech_stack": []}

    with patch("email_generator._call_layer1_llm", return_value=fake_bundle), \
         patch("email_generator._call_layer2_llm", return_value=fake_draft):
        out = gen.generate_email("hiring_manager", jd, contact, research_brief={})

    assert out["subject"] == "narrow agents at Klarity"
    assert out["body"].startswith("Hi Andrew,")
    assert "LangGraph" in out["body"]


def test_generate_email_non_hm_persona_stays_on_single_layer(monkeypatch):
    gen = _make_generator()
    # Sentinel: if two-layer path is invoked, these raise.
    monkeypatch.setattr("email_generator._call_layer1_llm",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("layer1 should not run")))
    monkeypatch.setattr("email_generator._call_layer2_llm",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("layer2 should not run")))
    # The old generate_icebreaker path hits gpt-4o; stub it too.
    from email_generator import IcebreakerOutput

    def _fake_old(*args, **kwargs):
        return IcebreakerOutput(
            icebreaker="Short opener.",
            company_short="Acme",
            role_short="the SE role",
            their_challenge="",
            subject_hook="quick hello",
            curiosity_question="What's your favorite problem lately?",
        )
    monkeypatch.setattr(EmailGenerator, "generate_icebreaker", _fake_old)

    contact = {"persona": "senior_ic", "first_name": "Dana", "company": "Acme"}
    jd = {"role_title": "Analyst", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []}
    out = gen.generate_email("senior_ic", jd, contact, research_brief={})
    assert "subject" in out and "body" in out
```

- [ ] **Step 2: Confirm failure**

Run: `pytest tests/test_email_drafter.py::test_generate_email_two_layer_routes_hm_through_new_path -v`
Expected: FAIL — either `AssertionError` from the sentinel (old path invoked) or missing fields.

- [ ] **Step 3: Add `_generate_email_two_layer` and flip `generate_email`**

Add to `EmailGenerator` (after `_scan_banned_phrases`):

```python
    # ─── Two-layer orchestrator ─────────────────────────────────────────────
    def _generate_email_two_layer(self, persona: str, jd_data: dict, recipient: dict,
                                  research_brief: dict = None) -> dict:
        bundle = self.summarize_recipient(recipient, jd_data, research_brief or {})
        flavor = _pick_flavor(recipient)
        achievement = self._select_proof_point(jd_data, extra_keywords=list(bundle.topical_overlap_keywords))
        draft = self.compose_email(
            bundle=bundle,
            persona=persona,
            flavor=flavor,
            jd_data=jd_data,
            achievement_text=achievement or "",
            recipient=recipient,
        )
        draft = self._enforce_slot_lengths(draft)
        draft = self._scan_banned_phrases(draft)
        return self._render_email_from_slots(draft, recipient)
```

Then replace the body of `generate_email` (currently at line 362-368):
```python
    def generate_email(self, persona: str, jd_data: dict, recipient: dict, research_brief: dict = None) -> dict:
        if persona in ("hiring_manager", "recruiter"):
            return self._generate_email_two_layer(persona, jd_data, recipient, research_brief)

        # Legacy single-layer path for senior_ic / bridge_contact / bc_alumni.
        ice = self.generate_icebreaker(persona, recipient, jd_data, research_brief)
        proof_point = ""  # legacy path does not call the two-layer proof selector
        return self._assemble_email(persona, ice, proof_point, recipient)
```

- [ ] **Step 4: Run tests**

Run: `pytest tests/test_email_drafter.py tests/test_enrichment_gates.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): wire two-layer orchestrator into generate_email"
```

---

## Task 12: Test fixtures + manual smoke script

Opt-in smoke that exercises the full pipeline on three fixtures with live LLMs.

**Files:**
- Create: `tests/fixtures/__init__.py`
- Create: `tests/fixtures/contact_hm_active_hiring.json`
- Create: `tests/fixtures/contact_hm_standard.json`
- Create: `tests/fixtures/contact_recruiter.json`
- Create: `tests/manual/smoke_two_layer.py`

- [ ] **Step 1: Create fixtures directory + three contact fixtures**

Create `tests/fixtures/__init__.py` as an empty file.

Create `tests/fixtures/contact_hm_active_hiring.json`:
```json
{
  "persona": "hiring_manager",
  "first_name": "Andrew",
  "last_name": "Antos",
  "name": "Andrew Antos",
  "linkedin_url": "https://www.linkedin.com/in/andrewantos",
  "city": "San Francisco Bay Area",
  "enriched_title": "Co-Founder & CEO",
  "enriched_company": "Klarity",
  "current_company_slug": "klarityai",
  "headline": "CEO at Klarity — AI agents for finance teams",
  "about": "Klarity builds AI agents that read contracts and invoices so finance teams can stop copy-pasting from PDFs. We just shipped an agent framework that lets customers spin up a dedicated agent per document type in under an hour.",
  "experience": [
    {"company": "Klarity", "company_slug": "klarityai", "title": "Co-Founder & CEO", "duration": "2019 – Present", "end_date": null, "description": "Founded Klarity. Raised Series B in March 2026."}
  ],
  "post_items": [
    {"id": "7307654321098765432", "title": "Hiring a Founding Solutions Engineer to own post-sales for our biggest accounts. DM me if you have shipped AI in a B2B SaaS context.", "link": "", "interaction": "posted", "ts_iso": "2026-04-10T16:02:45+00:00"}
  ],
  "recent_activity": "Hiring a Founding Solutions Engineer to own post-sales",
  "seniority_signals": ["chief", "co-founder"],
  "active_hiring_signal": true,
  "hiring_signal_post": {"post_id": "7307654321098765432", "post_title_excerpt": "Hiring a Founding Solutions Engineer to own post-sales for our biggest accounts. DM me if you have shipped AI in a B2B SaaS context.", "post_ts_iso": "2026-04-10T16:02:45+00:00", "source": "post"}
}
```

Create `tests/fixtures/contact_hm_standard.json`:
```json
{
  "persona": "hiring_manager",
  "first_name": "Jane",
  "last_name": "Park",
  "name": "Jane Park",
  "linkedin_url": "https://www.linkedin.com/in/janepark-klarity",
  "city": "San Francisco",
  "enriched_title": "Director of Solutions Engineering",
  "enriched_company": "Klarity",
  "current_company_slug": "klarityai",
  "headline": "Director of SE at Klarity | ex-Stripe",
  "about": "Leading Solutions Engineering at Klarity. Spent 4 years at Stripe running SE for mid-market APIs. Interested in the tradeoffs between narrow agents and monolithic LLMs in production.",
  "experience": [
    {"company": "Klarity", "company_slug": "klarityai", "title": "Director of SE", "duration": "2024 – Present", "end_date": null, "description": ""},
    {"company": "Stripe", "company_slug": "stripe", "title": "Senior SE", "duration": "2020 – 2024", "end_date": "2024-08", "description": "Mid-market API onboarding."}
  ],
  "post_items": [
    {"id": "7311111111111111111", "title": "Six months in, the tradeoff between narrow agents and monolithic LLMs keeps showing up in our eval cost curves.", "link": "", "interaction": "posted", "ts_iso": "2026-03-28T10:00:00+00:00"}
  ],
  "recent_activity": "narrow agents vs monolithic LLMs eval cost",
  "seniority_signals": ["director"],
  "active_hiring_signal": false,
  "hiring_signal_post": {}
}
```

Create `tests/fixtures/contact_recruiter.json`:
```json
{
  "persona": "recruiter",
  "first_name": "Sarah",
  "last_name": "Chen",
  "name": "Sarah Chen",
  "linkedin_url": "https://www.linkedin.com/in/sarahchen-klarity",
  "city": "Austin, TX",
  "enriched_title": "Technical Recruiter",
  "enriched_company": "Klarity",
  "current_company_slug": "klarityai",
  "headline": "Technical Recruiter @ Klarity | Hiring across GTM & Engineering",
  "about": "Filling SE, AE, and ML Engineer roles at Klarity through 2026.",
  "experience": [],
  "post_items": [],
  "recent_activity": "",
  "seniority_signals": [],
  "active_hiring_signal": false,
  "hiring_signal_post": {}
}
```

- [ ] **Step 2: Create the smoke runner**

Create `tests/manual/smoke_two_layer.py`:
```python
"""Opt-in smoke test for the two-layer drafter.

Usage:
    RUN_LLM_SMOKE=1 PYTHONPATH=. python tests/manual/smoke_two_layer.py

Requires: OPENAI_API_KEY in .env. Spends real tokens.
"""
import json
import os
import sys
from pathlib import Path

if os.getenv("RUN_LLM_SMOKE") != "1":
    print("Set RUN_LLM_SMOKE=1 to run this smoke test. Exiting.")
    sys.exit(0)

from email_generator import EmailGenerator  # noqa: E402

FIXTURES = Path(__file__).parent.parent / "fixtures"

jd_data = {
    "role_title": "Founding Solutions Engineer",
    "strategic_goal": "own post-sales delivery for Klarity's largest AI-agent customers",
    "core_skills": ["SQL", "Python", "API integration", "post-sales"],
    "domain_keywords": ["B2B SaaS", "AI agents", "finance automation"],
    "niche_tech_stack": ["Snowflake", "LangGraph"],
    "team_keyword": "SE",
    "team_keyword_2": "Solutions Engineering",
    "has_abbreviation": True,
    "role_inferred_team": "Solutions Engineering",
}

research_brief = {
    "recipient_detail": "Andrew spoke at SaaStr 2026 about agent-per-workflow vs. monolithic LLMs in finance automation.",
    "company_news": "Klarity closed a $70M Series B led by Tiger in March 2026.",
    "team_context": "",
}


def main():
    gen = EmailGenerator()
    for fname in ["contact_hm_active_hiring.json", "contact_hm_standard.json", "contact_recruiter.json"]:
        path = FIXTURES / fname
        contact = json.loads(path.read_text())
        print(f"\n{'='*70}")
        print(f"FIXTURE: {fname}   persona={contact['persona']}   active_hiring={contact.get('active_hiring_signal')}")
        print('='*70)

        bundle = gen.summarize_recipient(contact, jd_data, research_brief)
        print("\n--- RecipientInsightBundle ---")
        print(bundle.model_dump_json(indent=2))

        email = gen.generate_email(contact["persona"], jd_data, contact, research_brief=research_brief)
        print("\n--- EMAIL ---")
        print(f"Subject: {email['subject']}")
        print()
        print(email["body"])


if __name__ == "__main__":
    main()
```

- [ ] **Step 3: Verify fixtures parse**

Run:
```bash
python -c "import json; [json.loads(open(f).read()) for f in ['tests/fixtures/contact_hm_active_hiring.json', 'tests/fixtures/contact_hm_standard.json', 'tests/fixtures/contact_recruiter.json']]; print('ok')"
```
Expected output: `ok`.

- [ ] **Step 4: Verify the smoke script is skippable when RUN_LLM_SMOKE is unset**

Run: `python tests/manual/smoke_two_layer.py`
Expected: `Set RUN_LLM_SMOKE=1 to run this smoke test. Exiting.` (exit 0)

- [ ] **Step 5: Commit**

```bash
git add tests/fixtures/ tests/manual/smoke_two_layer.py
git commit -m "test(email-drafter): add fixtures and opt-in live LLM smoke"
```

---

## Done criteria

- All new tests pass: `pytest tests/test_email_drafter.py tests/test_enrichment_gates.py -v`
- Existing tests still pass (no regressions).
- `RUN_LLM_SMOKE=1 PYTHONPATH=. python tests/manual/smoke_two_layer.py` runs end-to-end on 3 fixtures and produces plausible emails for eyeball review.
- Old single-layer path (`_build_recipient_context`, old `generate_icebreaker`, old `_assemble_email`) is unchanged and still serves `senior_ic`, `bridge_contact`, `bc_alumni`.
