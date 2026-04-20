# Design — Approach C: Per-Email LLM Selector for Career-Ledger Proof Selection

**Date:** 2026-04-19
**Status:** Standalone design. Independent of any other proof-selection approach.
**Scope:** Replace the proof-line selector inside `_generate_email_two_layer` (HM / recruiter path) with a single per-email LLM call that reads the icebreaker passage, the JD, and the full achievement inventory, and returns the id of the best-fitting achievement.

---

## 1. Problem

Given, per email:

- An **icebreaker passage** composed of `bundle.best_signal_quote`, `bundle.current_focus`, `bundle.inferred_challenge` produced by Layer 1 of the two-layer drafter.
- A **JD** with `core_skills`, `domain_keywords`, `niche_tech_stack`, `role_title`.
- The **career ledger** with ~40 achievements across `work_experience` and `independent_projects`.

Pick the single achievement whose `action` + `outcome` reads as a natural topical follow-on to the icebreaker while still being role-relevant, so the proof line shares vocabulary with the opener instead of feeling stapled on.

## 2. Approach

Inside `_generate_email_two_layer`, replace the call to `_select_proof_point` with one LLM call:

- **Model:** `gpt-4.1-mini` (cheap, low latency, JSON mode).
- **Input:** icebreaker passage + JD summary + compact achievement inventory (one line per achievement: `{id}: {action}`).
- **Output:** strict JSON `{"chosen_id": "autismgpt_1", "reasoning_brief": "≤20 words why"}`.
- **Use:** look up the achievement by id, then run the existing `_select_proof_point` *formatting* helpers (strip leading "I ", lowercase first letter, prepend `"At {company}, I ..."`). Selection and formatting stay cleanly separated.

## 3. Prompt sketch

**System:**

> You pick the single career achievement most topically continuous with the recipient's own words and the role, so a cold email's proof line reads as a natural follow-on to its opener. Favor topical overlap with the recipient's passage; break ties on role relevance. Return JSON only — no prose.

**User:**

```
RECIPIENT OPENER (what we will quote back to them):
{best_signal_quote}

RECIPIENT CONTEXT:
- Current focus: {current_focus}
- Inferred challenge: {inferred_challenge}

ROLE:
- Title: {role_title}
- Core skills: {core_skills}
- Domain: {domain_keywords}
- Niche stack: {niche_tech_stack}

CANDIDATES (pick exactly one id from this list):
- autismgpt_1: Lifted paid-to-active conversion from 14% to 47% across 3 cohorts...
- autismgpt_2: Identified the activation gap and marketing-vs-legal mismatch...
- ... (all ~40 achievements, one line each, ≈30 tokens per line)

Return strictly: {"chosen_id": "<id>", "reasoning_brief": "<≤20 words>"}
```

Use OpenAI JSON mode (`response_format={"type": "json_object"}`) so the parser does not have to defend against prose leakage.

## 4. Data shape

No sidecar file. Candidate lines are built once at `EmailGenerator.__init__` from the in-memory `career_ledger` and cached on `self._candidate_lines: str`. A parallel `self._achievement_by_id: dict[str, tuple[company, achievement]]` lookup is built in the same pass.

## 5. Cost & latency budget

- Input tokens: ~40 bullets × ~30 tokens + ~200 tokens opener/JD ≈ **1,400 tokens/email**.
- Output tokens: ≤50.
- `gpt-4.1-mini` pricing → ≈ **$0.0003 per email**.
- Latency: ~300–600ms (JSON mode adds a small overhead).

At 300 emails/week (the pipeline's current drafting ceiling), that is ≈ $0.09/week in selection cost. Cache-wise, the ~1,100-token candidate block is stable between ledger edits, so provider-side prompt caching would drop cost further — not required for v1.

## 6. Error handling

1. **Malformed JSON or non-JSON prose** → retry once with a stricter user-prompt suffix (`Respond with valid JSON object ONLY.`). Second failure → fall back to the ledger's first achievement in the first work-experience role (the same fallback `_select_proof_point` uses today).
2. **`chosen_id` not in inventory** → treat as malformed; retry once, then fallback.
3. **LLM call raises / times out** → fall back immediately; log once per run. Do not block email generation.
4. **Empty icebreaker passage** (deterministic Layer 1 fallback) → skip the LLM call; use `_select_proof_point`'s original JD-only path. No point spending a call when there is no recipient signal to match against.

## 7. Testing

**Unit (no LLM):**

- `test_build_candidate_lines_has_all_ids` — inventory includes every `id` in the ledger, stable order.
- `test_select_proof_point_llm_mocked_success` — mock client returns `{"chosen_id": "autismgpt_1", ...}` → formatted proof string starts with `"At AutismGPT, I"`.
- `test_select_proof_point_llm_malformed_then_fallback` — first call returns garbage, second call also fails → expect fallback to first-role-first-achievement path.
- `test_select_proof_point_llm_unknown_id_falls_back` — mock returns an id not in inventory → fallback.
- `test_select_proof_point_llm_empty_icebreaker_skips_call` — empty bundle text → LLM client is NOT called; original JD-only `_select_proof_point` returns.

**Integration (opt-in, LLM-gated):**

- 3 hand-picked (icebreaker → expected_id) pairs in a fixture. Run with real LLM, assert selector returns `expected_id` in ≥ 2/3 runs. Gated by `LLM_SMOKE=1` env var so CI stays offline by default.

## 8. Files touched

| File | Change |
|---|---|
| `email_generator.py` | In `__init__`: build `_candidate_lines` + `_achievement_by_id` once. Add `_select_proof_point_llm(bundle, jd_data) -> str`. Update `_generate_email_two_layer` to call the new selector in place of `_select_proof_point` (keep the old keyword-based selector reachable for the legacy single-layer path and as a hard fallback). |
| `tests/test_email_drafter.py` | 5 new unit tests + 1 opt-in integration test (see §7). |

No new files, no sidecar, no indexing step, no build script.

## 9. Out of scope

- Keyword- or embedding-based scoring — C replaces the selection logic in the two-layer path wholesale; it does not stack with either.
- Legacy single-layer path (`senior_ic`, `bridge_contact`, `bc_alumni`) — untouched; it continues to use the keyword-based `_select_proof_point`.
- Prompt changes to Layer 1 or Layer 2 of the drafter.
- Provider-side prompt caching of the candidate block — a future optimization, not v1.
- Top-k selection (e.g. returning three candidates for A/B drafts) — cheap to add if needed, not v1.

## 10. Decision points / open questions

1. **Log `reasoning_brief` per email?** Recommend yes — ~20 output tokens, zero marginal cost, huge debugging value when a pick looks wrong. Write to `data/proof_selection_log.jsonl` with `{ts, contact, chosen_id, reasoning_brief}`.
2. **Model choice.** `gpt-4.1-mini` is the default. If picks feel shallow, bump to `gpt-4.1` (~5× cost, still negligible at 300 emails/week).
3. **Achievement inventory trimming.** ~40 bullets fits easily. If the ledger grows past ~100, pre-filter by JD keyword match to top-N before handing to the LLM. Not needed today.
4. **Reasoning field length cap.** Enforce ≤ 20 words in the prompt. No downstream consumer cares about the value beyond logging, so do not over-engineer.

## 11. Validation plan

1. Implement and unit-test (offline).
2. Run `LLM_SMOKE=1 pytest -k proof_point_llm` — 3 hand-picked cases pass.
3. Run a full `HM_ONLY=1 MAX_PER_PERSONA=10 MAX_TOTAL=10 python main.py` and manually review 10 drafts: does the proof line share vocabulary with the icebreaker in ≥ 8/10?
4. If ≥ 8/10 pass, promote. Otherwise, revisit prompt wording or model choice (§10.2).
