# LLM Experience Selector Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.
> **For agentic workers:** superpowers:subagent-driven-development is also acceptable if executing in this session with review after each task.

**Goal:** Replace direct semantic proof selection on the two-layer email path with a small LLM selector that chooses one curated, pre-written experience bullet, while keeping the semantic selector as the fallback.

**Architecture:** `EmailGenerator` still owns Layer 1, Layer 2, and the legacy semantic scorer. A new `experience_selector.py` module owns loading `data/experience_bullets.json`, calling the selector LLM, validating the chosen id, logging outcomes, and dispatching fallback through a caller-provided semantic fallback function. Layer 2 gets two explicit prompt branches: verbatim curated proof lines for `source="llm"` and the legacy paraphrase branch for `source="fallback"`.

**Tech Stack:** Python 3, OpenAI SDK chat parse API, Pydantic, pytest, JSON fixtures, existing `career_ledger.index.json` semantic fallback.

**Source spec:** `docs/superpowers/specs/2026-04-20-llm-experience-selector-design.md`

---

## File Structure

| File | Purpose |
|---|---|
| `data/experience_bullets.json` | Curated production bullet pool. Already drafted; commit as part of this feature. |
| `experience_selector.py` | New Layer-1b selector module: pool loader, LLM call, validation, fallback dispatch, JSONL logging. |
| `tests/fixtures/experience_bullets.test.json` | Small deterministic pool for unit tests. |
| `tests/test_experience_selector.py` | New unit tests for happy path and every fallback trigger. |
| `tests/conftest.py` | Pin `EXPERIENCE_BULLETS_PATH` to the fixture and clear selector cache between tests. |
| `email_generator.py` | Add `icebreaker_text` to Layer-1 output, call `select_experience`, branch Layer-2 prompts, add env rollback flag. |
| `tests/test_email_drafter.py` | Integration tests for two-layer selector wiring and Layer-2 prompt contract. |
| `.env.example` | Document `USE_LLM_EXPERIENCE_SELECTOR` and optional `EXPERIENCE_BULLETS_PATH`. |
| `docs/COLD_EMAIL_VIDEO_ANALYSIS.md` | Append one short regression replay note after manual replay. |

Each task below is bounded. Commit after each green task.

---

## Task 1: Add selector fixture and test pinning

**Files:**
- Create: `tests/fixtures/experience_bullets.test.json`
- Modify: `tests/conftest.py`

- [ ] **Step 1: Add the test fixture**

Create `tests/fixtures/experience_bullets.test.json`:

```json
{
  "experiences": [
    {
      "id": "bullet_agent",
      "tags": ["agentic-workflow"],
      "proof_line": "I shipped a LangGraph workflow that cut post-sales handoff time from 21 days to 6 days.",
      "source_ledger_id": "agent_1"
    },
    {
      "id": "bullet_kyc",
      "tags": ["kyc-sanctions-triage"],
      "proof_line": "I worked roughly 50 KYC and sanctions cases a day using SQL pulls across IP, case history, and alert volume.",
      "source_ledger_id": "kyc_1"
    },
    {
      "id": "bullet_outbound",
      "tags": ["outbound-gtm-engineering"],
      "proof_line": "I built a Clay plus Instantly outbound loop that produced nine trial signups from 120 hand-reviewed prospects.",
      "source_ledger_id": "gtm_1"
    }
  ]
}
```

- [ ] **Step 2: Extend the autouse fixture**

Modify `tests/conftest.py` so every test points `experience_selector.EXPERIENCE_BULLETS_PATH` at the fixture if the module exists:

```python
@pytest.fixture(autouse=True)
def _point_experience_bullets_path(monkeypatch):
    try:
        import experience_selector as selector
    except ModuleNotFoundError:
        return

    fixture_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "fixtures",
        "experience_bullets.test.json",
    )
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", fixture_path)
    if hasattr(selector, "_POOL_CACHE"):
        selector._POOL_CACHE.clear()
```

- [ ] **Step 3: Run fixture-only smoke check**

Run: `pytest tests/test_email_drafter.py::test_email_draft_roundtrip -v`

Expected: PASS. The new fixture hook should be inert before `experience_selector.py` exists.

- [ ] **Step 4: Commit**

```bash
git add tests/fixtures/experience_bullets.test.json tests/conftest.py
git commit -m "test(email-drafter): add experience bullet fixture"
```

---

## Task 2: Implement pool loading and validation

**Files:**
- Create: `experience_selector.py`
- Test: `tests/test_experience_selector.py`

- [ ] **Step 1: Write failing loader tests**

Create `tests/test_experience_selector.py`:

```python
import json

import pytest


def test_load_experience_pool_reads_fixture():
    import experience_selector as selector

    pool = selector.load_experience_pool()

    assert [item["id"] for item in pool] == [
        "bullet_agent",
        "bullet_kyc",
        "bullet_outbound",
    ]
    assert pool[0]["proof_line"].startswith("I shipped a LangGraph")


def test_load_experience_pool_missing_file_raises(tmp_path, monkeypatch):
    import experience_selector as selector

    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", str(tmp_path / "missing.json"))
    selector._POOL_CACHE.clear()

    with pytest.raises(RuntimeError, match="experience_bullets"):
        selector.load_experience_pool()


def test_load_experience_pool_rejects_duplicate_ids(tmp_path, monkeypatch):
    import experience_selector as selector

    path = tmp_path / "dupes.json"
    path.write_text(json.dumps({
        "experiences": [
            {"id": "same", "tags": ["a"], "proof_line": "one", "source_ledger_id": "x"},
            {"id": "same", "tags": ["b"], "proof_line": "two", "source_ledger_id": "y"},
        ]
    }))
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", str(path))
    selector._POOL_CACHE.clear()

    with pytest.raises(RuntimeError, match="duplicate"):
        selector.load_experience_pool()
```

- [ ] **Step 2: Verify tests fail**

Run: `pytest tests/test_experience_selector.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'experience_selector'`.

- [ ] **Step 3: Implement the loader**

Create `experience_selector.py`:

```python
import json
import os
from pathlib import Path


EXPERIENCE_BULLETS_PATH = os.getenv(
    "EXPERIENCE_BULLETS_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "experience_bullets.json"),
)

_POOL_CACHE: dict[str, tuple[float, list[dict]]] = {}


def load_experience_pool() -> list[dict]:
    path = Path(EXPERIENCE_BULLETS_PATH)
    if not path.exists():
        raise RuntimeError(f"experience_bullets file missing: {path}")

    stat = path.stat()
    cache_key = str(path)
    cached = _POOL_CACHE.get(cache_key)
    if cached and cached[0] == stat.st_mtime:
        return cached[1]

    with path.open("r", encoding="utf-8") as f:
        payload = json.load(f)

    experiences = payload.get("experiences")
    if not isinstance(experiences, list):
        raise RuntimeError("experience_bullets must contain an experiences array")

    seen = set()
    for item in experiences:
        if not isinstance(item, dict):
            raise RuntimeError("experience entries must be objects")
        item_id = item.get("id")
        if not item_id:
            raise RuntimeError("experience entry missing id")
        if item_id in seen:
            raise RuntimeError(f"duplicate experience id: {item_id}")
        seen.add(item_id)
        if not item.get("proof_line"):
            raise RuntimeError(f"experience {item_id} missing proof_line")
        if not item.get("source_ledger_id"):
            raise RuntimeError(f"experience {item_id} missing source_ledger_id")
        tags = item.get("tags")
        if not isinstance(tags, list) or not tags:
            raise RuntimeError(f"experience {item_id} missing tags")

    _POOL_CACHE[cache_key] = (stat.st_mtime, experiences)
    return experiences
```

- [ ] **Step 4: Verify loader tests pass**

Run: `pytest tests/test_experience_selector.py -v`

Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add experience_selector.py tests/test_experience_selector.py
git commit -m "feat(email-drafter): load curated experience bullets"
```

---

## Task 3: Add selector LLM call wrapper

**Files:**
- Modify: `experience_selector.py`
- Test: `tests/test_experience_selector.py`

- [ ] **Step 1: Write failing call-wrapper tests**

Append:

```python
def test_call_selector_llm_returns_parsed_id(monkeypatch):
    import experience_selector as selector

    captured = {}

    class _Parsed:
        chosen_experience_id = "bullet_agent"

    class _Message:
        parsed = _Parsed()

    class _Choice:
        message = _Message()

    class _Response:
        choices = [_Choice()]

    class _Completions:
        def parse(self, **kwargs):
            captured.update(kwargs)
            return _Response()

    class _Chat:
        completions = _Completions()

    class _Beta:
        chat = _Chat()

    class _Client:
        beta = _Beta()

    monkeypatch.setattr(selector, "client", _Client())
    pool = selector.load_experience_pool()

    chosen = selector._call_selector_llm(
        icebreaker_text="Saw your post on agent-per-workflow systems.",
        experiences=pool,
        recipient_ctx={"recipient_role": "Head of Solutions", "jd_title": "Solutions Engineer"},
    )

    assert chosen == "bullet_agent"
    assert captured["model"] == selector._SELECTOR_MODEL
    assert captured["temperature"] == 0.2
    assert "Return only the id" in captured["messages"][0]["content"]
    assert "bullet_agent" in captured["messages"][1]["content"]
```

- [ ] **Step 2: Verify it fails**

Run: `pytest tests/test_experience_selector.py::test_call_selector_llm_returns_parsed_id -v`

Expected: FAIL with missing `_call_selector_llm`.

- [ ] **Step 3: Implement schema and wrapper**

Add to `experience_selector.py`:

```python
from openai import OpenAI
from pydantic import BaseModel, Field


client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
_SELECTOR_MODEL = os.getenv("EXPERIENCE_SELECTOR_MODEL", "gpt-4o-mini")


class SelectorOutput(BaseModel):
    chosen_experience_id: str = Field(description="The id of the selected curated experience.")


_SELECTOR_SYSTEM_PROMPT = """You pair a cold-email icebreaker with one pre-written experience bullet.

Rules:
- Pick the experience whose topic best matches what the icebreaker is about.
- Return only the id. No explanation.
- If nothing matches closely, return the experience you'd least regret using - do not refuse.

Output JSON schema: {"chosen_experience_id": "<id>"}"""


def _call_selector_llm(
    *,
    icebreaker_text: str,
    experiences: list[dict],
    recipient_ctx: dict | None = None,
) -> str:
    compact_experiences = [
        {
            "id": item["id"],
            "tags": item["tags"],
            "proof_line": item["proof_line"],
        }
        for item in experiences
    ]
    user_payload = {
        "icebreaker_text": icebreaker_text,
        "recipient_role": (recipient_ctx or {}).get("recipient_role", ""),
        "jd_title": (recipient_ctx or {}).get("jd_title", ""),
        "experiences": compact_experiences,
    }
    response = client.beta.chat.completions.parse(
        model=_SELECTOR_MODEL,
        messages=[
            {"role": "system", "content": _SELECTOR_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        response_format=SelectorOutput,
        temperature=0.2,
        timeout=8,
    )
    return response.choices[0].message.parsed.chosen_experience_id
```

- [ ] **Step 4: Verify wrapper test passes**

Run: `pytest tests/test_experience_selector.py::test_call_selector_llm_returns_parsed_id -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add experience_selector.py tests/test_experience_selector.py
git commit -m "feat(email-drafter): add experience selector llm wrapper"
```

---

## Task 4: Implement `select_experience` fallback dispatcher and logging

**Files:**
- Modify: `experience_selector.py`
- Test: `tests/test_experience_selector.py`

- [ ] **Step 1: Write failing selection tests**

Append:

```python
def test_select_experience_happy_path(monkeypatch):
    import experience_selector as selector

    monkeypatch.setattr(selector, "_call_selector_llm", lambda **kwargs: "bullet_agent")

    out = selector.select_experience(
        icebreaker_text="Their post was about agent workflow boundaries.",
        recipient_ctx={"recipient_role": "Head of Solutions", "jd_title": "Solutions Engineer"},
        fallback_fn=lambda: "fallback should not run",
    )

    assert out == {
        "proof_line": "I shipped a LangGraph workflow that cut post-sales handoff time from 21 days to 6 days.",
        "source": "llm",
        "experience_id": "bullet_agent",
    }


def test_select_experience_unknown_id_falls_back(monkeypatch):
    import experience_selector as selector

    monkeypatch.setattr(selector, "_call_selector_llm", lambda **kwargs: "missing")

    out = selector.select_experience(
        icebreaker_text="Their post was about agent workflow boundaries.",
        recipient_ctx={},
        fallback_fn=lambda: "At LegacyCo, I shipped a fallback proof line",
    )

    assert out["source"] == "fallback"
    assert out["experience_id"] is None
    assert out["proof_line"] == "At LegacyCo, I shipped a fallback proof line"


def test_select_experience_empty_icebreaker_falls_back_without_llm(monkeypatch):
    import experience_selector as selector

    def fail(**kwargs):
        raise AssertionError("LLM should not be called")

    monkeypatch.setattr(selector, "_call_selector_llm", fail)

    out = selector.select_experience(
        icebreaker_text="",
        recipient_ctx={},
        fallback_fn=lambda: "semantic fallback",
    )

    assert out == {"proof_line": "semantic fallback", "source": "fallback", "experience_id": None}


def test_select_experience_api_error_falls_back(monkeypatch):
    import experience_selector as selector

    def boom(**kwargs):
        raise TimeoutError("slow")

    monkeypatch.setattr(selector, "_call_selector_llm", boom)

    out = selector.select_experience(
        icebreaker_text="agent workflow post",
        recipient_ctx={},
        fallback_fn=lambda: "semantic fallback",
    )

    assert out["source"] == "fallback"
    assert out["proof_line"] == "semantic fallback"


def test_select_experience_logs_fallback(tmp_path, monkeypatch):
    import json
    import experience_selector as selector

    log_path = tmp_path / "selector.jsonl"
    monkeypatch.setattr(selector, "ENRICHMENT_FILL_LOG_PATH", str(log_path))
    monkeypatch.setattr(selector, "_call_selector_llm", lambda **kwargs: "missing")

    selector.select_experience(
        icebreaker_text="agent workflow post",
        recipient_ctx={"recipient_role": "Director"},
        fallback_fn=lambda: "semantic fallback",
    )

    rows = [json.loads(line) for line in log_path.read_text().splitlines()]
    assert rows[-1]["event"] == "experience_selector"
    assert rows[-1]["source"] == "fallback"
    assert rows[-1]["reason"] == "unknown_id"
```

- [ ] **Step 2: Verify tests fail**

Run: `pytest tests/test_experience_selector.py -v`

Expected: FAIL with missing `select_experience`.

- [ ] **Step 3: Implement dispatcher**

Add:

```python
from datetime import datetime, timezone
from typing import Callable


ENRICHMENT_FILL_LOG_PATH = os.getenv(
    "ENRICHMENT_FILL_LOG_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "enrichment_fill_log.jsonl"),
)


def _log_selection(*, source: str, experience_id: str | None, reason: str, recipient_ctx: dict | None) -> None:
    row = {
        "event": "experience_selector",
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": source,
        "experience_id": experience_id,
        "reason": reason,
        "recipient_role": (recipient_ctx or {}).get("recipient_role", ""),
        "jd_title": (recipient_ctx or {}).get("jd_title", ""),
    }
    try:
        os.makedirs(os.path.dirname(ENRICHMENT_FILL_LOG_PATH), exist_ok=True)
        with open(ENRICHMENT_FILL_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _fallback(reason: str, fallback_fn: Callable[[], str], recipient_ctx: dict | None) -> dict:
    proof_line = fallback_fn()
    print(f"   [ExperienceSelector] fallback: {reason}")
    _log_selection(source="fallback", experience_id=None, reason=reason, recipient_ctx=recipient_ctx)
    return {"proof_line": proof_line, "source": "fallback", "experience_id": None}


def select_experience(
    *,
    icebreaker_text: str,
    recipient_ctx: dict | None,
    fallback_fn: Callable[[], str],
) -> dict:
    icebreaker_text = (icebreaker_text or "").strip()
    if not icebreaker_text:
        return _fallback("empty_icebreaker", fallback_fn, recipient_ctx)

    experiences = load_experience_pool()
    if not experiences:
        return _fallback("empty_pool", fallback_fn, recipient_ctx)

    by_id = {item["id"]: item for item in experiences}
    try:
        chosen_id = _call_selector_llm(
            icebreaker_text=icebreaker_text,
            experiences=experiences,
            recipient_ctx=recipient_ctx,
        )
    except Exception as e:
        return _fallback(f"api_error:{type(e).__name__}", fallback_fn, recipient_ctx)

    if chosen_id not in by_id:
        return _fallback("unknown_id", fallback_fn, recipient_ctx)

    selected = by_id[chosen_id]
    _log_selection(source="llm", experience_id=chosen_id, reason="selected", recipient_ctx=recipient_ctx)
    return {
        "proof_line": selected["proof_line"],
        "source": "llm",
        "experience_id": chosen_id,
    }
```

- [ ] **Step 4: Add empty-pool behavior**

If `load_experience_pool()` currently raises on an empty array, allow an empty `experiences` array to load successfully so `select_experience` can produce a normal fallback for the empty-pool test.

- [ ] **Step 5: Verify selector tests pass**

Run: `pytest tests/test_experience_selector.py -v`

Expected: all selector tests PASS.

- [ ] **Step 6: Commit**

```bash
git add experience_selector.py tests/test_experience_selector.py
git commit -m "feat(email-drafter): select curated experience with fallback"
```

---

## Task 5: Extend Layer-1 output with `icebreaker_text`

**Files:**
- Modify: `email_generator.py`
- Test: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing schema and prompt tests**

Append to `tests/test_email_drafter.py`:

```python
def test_recipient_insight_bundle_accepts_icebreaker_text():
    b = RecipientInsightBundle.model_validate({
        "best_signal": "post_insight",
        "best_signal_quote": "agent-per-workflow",
        "best_signal_source": "post:1",
        "current_focus": "agent workflows",
        "inferred_challenge": "",
        "topical_overlap_keywords": ["agent"],
        "relevant_experience": [],
        "hiring_signal": None,
        "icebreaker_text": "Saw your point on agent-per-workflow systems. That maps to the SE role.",
    })
    assert b.icebreaker_text.startswith("Saw your point")


def test_layer1_prompt_requests_icebreaker_text():
    gen = _make_generator()
    prompt = gen._build_layer1_user_prompt(
        {"first_name": "A", "last_name": "B", "persona": "hiring_manager"},
        {"role_title": "Solutions Engineer", "core_skills": [], "domain_keywords": []},
        {},
    )
    assert "icebreaker_text" in prompt
```

- [ ] **Step 2: Verify tests fail**

Run: `pytest tests/test_email_drafter.py::test_recipient_insight_bundle_accepts_icebreaker_text tests/test_email_drafter.py::test_layer1_prompt_requests_icebreaker_text -v`

Expected: FAIL because the schema and prompt do not include the new field.

- [ ] **Step 3: Add the field**

In `RecipientInsightBundle`, add:

```python
icebreaker_text: str = Field(
    default="",
    description="Finished 1-2 sentence opener Layer 2 can use or refine; max 35 words.",
)
```

- [ ] **Step 4: Update `_LAYER1_SYSTEM_PROMPT`**

Add a rule near the existing output rules:

```text
- `icebreaker_text`: write the finished 1-2 sentence opener using the selected best_signal_quote. This is the actual opener another model will read for experience matching. Keep it concrete, max 35 words.
```

- [ ] **Step 5: Update `_build_layer1_user_prompt`**

Add a final instruction line after `Persona`:

```python
"Return `icebreaker_text` as finished opener prose, not notes."
```

- [ ] **Step 6: Update `_fallback_bundle`**

Populate a deterministic fallback:

```python
icebreaker_text=f"I saw your work as {title} at {company}."
```

- [ ] **Step 7: Verify tests pass**

Run: `pytest tests/test_email_drafter.py::test_recipient_insight_bundle_accepts_icebreaker_text tests/test_email_drafter.py::test_layer1_prompt_requests_icebreaker_text tests/test_email_drafter.py::test_summarize_recipient_fallback_on_double_parse_failure -v`

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): expose layer1 icebreaker text"
```

---

## Task 6: Add explicit Layer-2 prompt branches

**Files:**
- Modify: `email_generator.py`
- Test: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing prompt tests**

Append:

```python
def test_compose_email_llm_source_uses_verbatim_prompt(monkeypatch):
    gen = _make_generator()
    bundle = _fake_bundle(quote="agent workflows", focus="workflow design")
    captured = {}

    def fake_layer2(system_prompt, user_prompt):
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        return EmailDraft(subject="s", icebreaker="ice.", proof_line="proof.", ask="ask?")

    monkeypatch.setattr("email_generator._call_layer2_llm", fake_layer2)
    gen.compose_email(
        bundle=bundle,
        persona="hiring_manager",
        flavor="standard",
        jd_data={"role_title": "SE", "strategic_goal": ""},
        achievement_text="I shipped a LangGraph workflow.",
        recipient={"first_name": "A", "enriched_company": "Klarity"},
        proof_source="llm",
    )

    assert "Place it in the body verbatim" in captured["system"]
    assert "Never paraphrase" in captured["system"]
    assert "Drawing on X" in captured["system"]
    assert "leveraging" in captured["system"]


def test_compose_email_fallback_source_keeps_legacy_paraphrase_prompt(monkeypatch):
    gen = _make_generator()
    bundle = _fake_bundle(quote="agent workflows", focus="workflow design")
    captured = {}

    def fake_layer2(system_prompt, user_prompt):
        captured["system"] = system_prompt
        return EmailDraft(subject="s", icebreaker="ice.", proof_line="proof.", ask="ask?")

    monkeypatch.setattr("email_generator._call_layer2_llm", fake_layer2)
    gen.compose_email(
        bundle=bundle,
        persona="hiring_manager",
        flavor="standard",
        jd_data={"role_title": "SE", "strategic_goal": ""},
        achievement_text="At LegacyCo, I shipped X.",
        recipient={"first_name": "A", "enriched_company": "Klarity"},
        proof_source="fallback",
    )

    assert "Paraphrase achievement_text" in captured["system"]
    assert "Place it in the body verbatim" not in captured["system"]
    assert "leveraging" in captured["system"]
```

- [ ] **Step 2: Verify tests fail**

Run: `pytest tests/test_email_drafter.py::test_compose_email_llm_source_uses_verbatim_prompt tests/test_email_drafter.py::test_compose_email_fallback_source_keeps_legacy_paraphrase_prompt -v`

Expected: FAIL because `compose_email` does not accept `proof_source`.

- [ ] **Step 3: Add prompt constants**

Add near `_VOICE_RULES`:

```python
_PROOF_LINE_VERBATIM_CONTRACT = """
The `proof_line` below is a pre-written sentence about your experience.
Place it in the body verbatim. You may adjust only tense or a pronoun.
Never paraphrase, rewrite, summarize, or wrap it in quotation marks.
Introduce it plainly - do not open with "Drawing on X", "That's why X",
"With that in mind X", or "Building on X". Let the sentence before it
set context, then drop the proof_line on its own line or its own sentence.
""".strip()
```

Replace `_VOICE_RULES` with the spec's voice block, preserving any existing company/location short-form rules only if they do not soften the new directive.

- [ ] **Step 4: Split prompt assembly**

Change `compose_email` signature:

```python
proof_source: str = "fallback",
```

Build the prompt like:

```python
base_prompt = _LAYER2_SYSTEM_PROMPTS[persona][flavor].strip()
if proof_source == "llm":
    base_prompt = base_prompt.replace(
        "proof_line: 1 sentence, 20-35 words. Paraphrase achievement_text into natural prose - do NOT wrap it in quotation marks or parentheses. Preserve all facts, numbers, and the company name. Tie it to one topical_overlap_keyword.",
        "proof_line: use the provided proof_line according to the verbatim contract below.",
    )
    system_prompt = base_prompt + "\n\n" + _PROOF_LINE_VERBATIM_CONTRACT + "\n\n" + _VOICE_RULES
else:
    system_prompt = base_prompt + "\n\n" + _VOICE_RULES
```

Apply the same replacement for the active-hiring and recruiter variants, or use a helper that rewrites the line containing `"Paraphrase achievement_text"` generically.

- [ ] **Step 5: Rename user prompt label when curated**

In `_build_layer2_user_prompt`, accept `proof_source` and use:

```python
label = "Curated proof_line to place verbatim:" if proof_source == "llm" else "Achievement to reference verbatim in proof_line:"
```

- [ ] **Step 6: Verify prompt tests pass**

Run: `pytest tests/test_email_drafter.py::test_compose_email_llm_source_uses_verbatim_prompt tests/test_email_drafter.py::test_compose_email_fallback_source_keeps_legacy_paraphrase_prompt -v`

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add curated proof prompt branch"
```

---

## Task 7: Wire selector into the two-layer orchestrator with env rollback

**Files:**
- Modify: `email_generator.py`
- Modify: `.env.example`
- Test: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing integration tests**

Append:

```python
def test_two_layer_path_uses_llm_experience_selector(monkeypatch):
    gen = _make_generator()
    fake_bundle = RecipientInsightBundle(
        best_signal="post_insight",
        best_signal_quote="Narrow agents beat monolithic LLMs.",
        best_signal_source="post:1",
        current_focus="scaling narrow agents",
        inferred_challenge="eval cost at scale",
        topical_overlap_keywords=["agent"],
        relevant_experience=[],
        hiring_signal=None,
        icebreaker_text="Saw your point on narrow agents beating monoliths.",
    )
    fake_draft = EmailDraft(
        subject="narrow agents",
        icebreaker="Saw your point on narrow agents.",
        proof_line="I shipped a LangGraph workflow that cut post-sales handoff time from 21 days to 6 days.",
        ask="Would 15 minutes on eval design be useful?",
    )

    calls = []

    def fake_select(**kwargs):
        calls.append(kwargs)
        return {
            "proof_line": "I shipped a LangGraph workflow that cut post-sales handoff time from 21 days to 6 days.",
            "source": "llm",
            "experience_id": "bullet_agent",
        }

    captured = {}

    def fake_compose(self, **kwargs):
        captured.update(kwargs)
        return fake_draft

    monkeypatch.setenv("USE_LLM_EXPERIENCE_SELECTOR", "true")
    monkeypatch.setattr("email_generator.select_experience", fake_select)
    monkeypatch.setattr("email_generator._call_layer1_llm", lambda *a, **k: fake_bundle)
    monkeypatch.setattr(EmailGenerator, "compose_email", fake_compose)

    out = gen.generate_email(
        "hiring_manager",
        {"role_title": "SE", "strategic_goal": "", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []},
        {"persona": "hiring_manager", "first_name": "A", "enriched_company": "Klarity"},
        research_brief={},
    )

    assert len(calls) == 1
    assert calls[0]["icebreaker_text"] == fake_bundle.icebreaker_text
    assert captured["achievement_text"].startswith("I shipped a LangGraph")
    assert captured["proof_source"] == "llm"
    assert "I shipped a LangGraph workflow" in out["body"]


def test_two_layer_selector_flag_false_uses_semantic(monkeypatch):
    gen = _make_generator()
    fake_bundle = _fake_bundle(quote="agent workflows", focus="workflow design")
    fake_bundle = fake_bundle.model_copy(update={"icebreaker_text": "agent opener"})

    monkeypatch.setenv("USE_LLM_EXPERIENCE_SELECTOR", "false")
    monkeypatch.setattr("email_generator._call_layer1_llm", lambda *a, **k: fake_bundle)
    monkeypatch.setattr(EmailGenerator, "_select_proof_point_semantic", lambda self, jd, bundle: "At LegacyCo, I shipped semantic proof")
    monkeypatch.setattr(EmailGenerator, "compose_email", lambda self, **kwargs: EmailDraft(
        subject="s", icebreaker="ice.", proof_line=kwargs["achievement_text"], ask="ask?"
    ))

    out = gen.generate_email(
        "hiring_manager",
        {"role_title": "SE", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []},
        {"persona": "hiring_manager", "first_name": "A", "enriched_company": "Klarity"},
        research_brief={},
    )

    assert "At LegacyCo, I shipped semantic proof" in out["body"]
```

- [ ] **Step 2: Verify tests fail**

Run: `pytest tests/test_email_drafter.py::test_two_layer_path_uses_llm_experience_selector tests/test_email_drafter.py::test_two_layer_selector_flag_false_uses_semantic -v`

Expected: FAIL because `select_experience` is not imported or called.

- [ ] **Step 3: Import selector and add env helper**

At top of `email_generator.py`:

```python
from experience_selector import select_experience
```

Add:

```python
def _use_llm_experience_selector() -> bool:
    return os.getenv("USE_LLM_EXPERIENCE_SELECTOR", "true").strip().lower() not in ("0", "false", "no", "off")
```

- [ ] **Step 4: Wire `_generate_email_two_layer`**

Replace direct semantic selection:

```python
if _use_llm_experience_selector():
    selection = select_experience(
        icebreaker_text=bundle.icebreaker_text,
        recipient_ctx={
            "recipient_role": recipient.get("enriched_title") or recipient.get("current_title", ""),
            "jd_title": jd_data.get("role_title", ""),
        },
        fallback_fn=lambda: self._select_proof_point_semantic(jd_data, bundle),
    )
    achievement = selection["proof_line"]
    proof_source = selection["source"]
else:
    achievement = self._select_proof_point_semantic(jd_data, bundle)
    proof_source = "fallback"
```

Pass `proof_source=proof_source` into `compose_email`.

- [ ] **Step 5: Document env flag**

Add to `.env.example`:

```dotenv
# Stage 4: Two-layer email proof selector
# true  = use LLM selector over data/experience_bullets.json, with semantic fallback
# false = skip selector and use the semantic career-ledger scorer directly
USE_LLM_EXPERIENCE_SELECTOR=true
# EXPERIENCE_BULLETS_PATH=/absolute/path/to/experience_bullets.json
```

- [ ] **Step 6: Verify integration tests pass**

Run: `pytest tests/test_email_drafter.py::test_two_layer_path_uses_llm_experience_selector tests/test_email_drafter.py::test_two_layer_selector_flag_false_uses_semantic -v`

Expected: PASS. If the second node id is mistyped, rerun with the full path:

```bash
pytest tests/test_email_drafter.py::test_two_layer_path_uses_llm_experience_selector tests/test_email_drafter.py::test_two_layer_selector_flag_false_uses_semantic -v
```

- [ ] **Step 7: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py .env.example
git commit -m "feat(email-drafter): route two-layer proof through experience selector"
```

---

## Task 8: Preserve fallback behavior if selector raises unexpectedly

**Files:**
- Modify: `email_generator.py`
- Test: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing defensive integration test**

Append:

```python
def test_two_layer_path_falls_back_if_selector_raises(monkeypatch):
    gen = _make_generator()
    fake_bundle = _fake_bundle(quote="agent workflows", focus="workflow design")
    fake_bundle = fake_bundle.model_copy(update={"icebreaker_text": "agent opener"})

    monkeypatch.setenv("USE_LLM_EXPERIENCE_SELECTOR", "true")
    monkeypatch.setattr("email_generator._call_layer1_llm", lambda *a, **k: fake_bundle)
    monkeypatch.setattr("email_generator.select_experience", lambda **kwargs: (_ for _ in ()).throw(RuntimeError("bad selector")))
    monkeypatch.setattr(EmailGenerator, "_select_proof_point_semantic", lambda self, jd, bundle: "At LegacyCo, I shipped semantic proof")
    monkeypatch.setattr(EmailGenerator, "compose_email", lambda self, **kwargs: EmailDraft(
        subject="s", icebreaker="ice.", proof_line=kwargs["achievement_text"], ask="ask?"
    ))

    out = gen.generate_email(
        "hiring_manager",
        {"role_title": "SE", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []},
        {"persona": "hiring_manager", "first_name": "A", "enriched_company": "Klarity"},
        research_brief={},
    )

    assert "At LegacyCo, I shipped semantic proof" in out["body"]
```

- [ ] **Step 2: Verify it fails if needed**

Run: `pytest tests/test_email_drafter.py::test_two_layer_path_falls_back_if_selector_raises -v`

Expected: FAIL if `_generate_email_two_layer` trusts `select_experience` exceptions.

- [ ] **Step 3: Add a defensive fallback around the selector call**

Wrap only the `select_experience` call:

```python
try:
    selection = select_experience(...)
except Exception as e:
    print(f"   [ExperienceSelector] unexpected failure, semantic fallback: {e}")
    selection = {
        "proof_line": self._select_proof_point_semantic(jd_data, bundle),
        "source": "fallback",
        "experience_id": None,
    }
```

- [ ] **Step 4: Verify test passes**

Run: `pytest tests/test_email_drafter.py::test_two_layer_path_falls_back_if_selector_raises -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "fix(email-drafter): keep semantic fallback on selector errors"
```

---

## Task 9: Regression checks and production pool validation

**Files:**
- Modify: `tests/test_experience_selector.py`
- Modify: `docs/COLD_EMAIL_VIDEO_ANALYSIS.md`

- [ ] **Step 1: Add production pool validation test**

Append:

```python
def test_production_experience_pool_has_expected_shape(monkeypatch):
    import os
    import experience_selector as selector

    prod_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "experience_bullets.json")
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", prod_path)
    selector._POOL_CACHE.clear()

    pool = selector.load_experience_pool()

    assert len(pool) == 15
    assert len({item["id"] for item in pool}) == 15
    assert all(item["proof_line"] for item in pool)
```

- [ ] **Step 2: Run targeted test suite**

Run:

```bash
pytest tests/test_experience_selector.py tests/test_email_drafter.py -v
```

Expected: PASS.

- [ ] **Step 3: Run full suite**

Run:

```bash
pytest -v
```

Expected: PASS. If tests that require unavailable external credentials fail, record exact failing tests and reasons in the final handoff before continuing.

- [ ] **Step 4: Manual replay of the nine two-layer drafts**

Run the existing manual replay or smoke path the repo uses for two-layer drafts. Start with:

```bash
python tests/manual/smoke_two_layer.py
```

Expected:
- Each two-layer draft contains the selected `proof_line` as an exact substring.
- No generated body contains `Drawing on "` or wraps the proof line in quotation marks.
- Surrounding prose follows the new voice directive better than the old samples.

- [ ] **Step 5: Append replay note**

Append to `docs/COLD_EMAIL_VIDEO_ANALYSIS.md`:

```markdown
## 2026-04-20 LLM Experience Selector Replay

- Replayed: 9 existing two-layer drafts.
- Selector result: [fill in count] / 9 picked a clearly on-topic curated proof line.
- Verbatim placement: [fill in count] / 9 contained the selected proof_line as an exact substring.
- Remaining issues: [brief notes, or "none observed in replay"].
```

- [ ] **Step 6: Commit**

```bash
git add tests/test_experience_selector.py docs/COLD_EMAIL_VIDEO_ANALYSIS.md data/experience_bullets.json
git commit -m "test(email-drafter): validate curated experience selector rollout"
```

---

## Final Verification

Run:

```bash
pytest tests/test_experience_selector.py tests/test_email_drafter.py -v
pytest -v
```

Expected:
- Selector unit tests cover happy path, unknown id, API timeout/error, empty icebreaker, empty pool, missing pool file, duplicate ids, production pool shape.
- Email drafter tests confirm two-layer personas call the selector when enabled, use semantic fallback when disabled or failed, and keep single-layer personas untouched.
- Full suite passes or only fails on documented external-credential tests.

---

## Execution Notes

- Do not touch `career_ledger.yaml` or `career_ledger.index.json` for this feature.
- Keep `data/experience_bullets.json` checked in as source data, not generated output.
- Avoid broad refactors in `email_generator.py`; the fallback semantic scorer is intentionally left in place.
- The selector module should not import `email_generator.py`; `email_generator.py` passes a fallback callback into `select_experience` to avoid a circular dependency.
- If the OpenAI SDK rejects `timeout` inside `client.beta.chat.completions.parse`, move the timeout to a client-level option or remove it and keep the API-error fallback tests mocked around generic exceptions.
