# LLM Experience Selector — Design Spec

**Date:** 2026-04-20
**Status:** Approved design, ready for implementation plan
**Branch:** `feat/llm-experience-selector` (to be cut from `main`)

## Goal

Replace the pure-semantic proof-point selector on the two-layer path with a small LLM call that picks from a hand-curated, pre-written experience pool. The selected bullet is a polished sentence that Layer-2 drops into the email verbatim, so the tone stays human and consistent across drafts. The existing semantic + JD-blend scorer stays wired as a fallback.

## Why this redesign

The current semantic scorer (approach A, shipped in `feat/split-enrichment`) picks the closest ledger `action` by cosine similarity and hands it to Layer-2 to paraphrase. Two problems in production:

1. **Selection drift.** The scorer picked tangential or off-topic actions on 4 of the 9 two-layer Gmail drafts reviewed. The raw ledger has 55 entries with noisy embeddings; blended scoring surfaces generic wins over situational ones.
2. **Paraphrase bug.** Layer-2 is instructed to paraphrase the ledger `action` into 1–2 sentences. In ~2 of 9 drafts it wraps the paraphrase in quotation marks with a `Drawing on "..."` prefix, or softens the specifics into buzzwords.

A hand-curated pool of 15 pre-written bullets, selected by a small LLM that sees the actual icebreaker text, fixes both. Picking from 15 pre-polished options is a cleaner signal than ranking 55 raw actions, and verbatim placement removes Layer-2's paraphrasing as a failure surface.

## Scope

**In scope:**
- New experience pool file at `data/experience_bullets.json`
- New Layer-1b LLM call (`experience_selector.py`) chained after the existing Layer-1a `summarize_recipient` call
- Layer-2 prompt rewrite: verbatim proof_line placement + spartan voice directive
- Fallback to existing `_select_proof_point_semantic` on Layer-1b failure
- Unit tests + fixtures + regression replay of existing 2L drafts

**Out of scope:**
- The single-layer path (senior_ic / bridge_contact / bc_alumni) — keeps `proof_point=""` as today
- Auto-generation of bullets from the ledger — bullets are hand-authored
- JD direction tagging (d1/d2 taxonomy) — rejected during design in favor of tag-free LLM selection
- Changes to `career_ledger.yaml` or the existing semantic selector code path (stays intact for fallback)

## Data model: `data/experience_bullets.json`

Flat JSON array. One entry per curated experience. The file is loaded once per run and passed to Layer-1b verbatim.

```json
{
  "experiences": [
    {
      "id": "bullet_conversion_lifecycle",
      "tags": ["conversion-lifecycle-optimization"],
      "proof_line": "At an early-stage consumer-health startup I took paid-to-active conversion from 14% to 47%. Stripe webhooks triggered a founder onboarding call, and a five-email sequence keyed to in-product events carried people the rest of the way. Held across three cohorts.",
      "source_ledger_id": "autismgpt_1"
    }
  ]
}
```

**Field contracts:**
- `id` (string, required, unique): stable identifier. Layer-1b returns this.
- `tags` (array of strings, required, 1–2 entries): specific not generic (e.g. `fraud-pattern-detection`, not `fraud` + `risk` + `investigation`). Informational for the selector LLM; no filtering.
- `proof_line` (string, required): the sentence(s) Layer-2 will drop in. Human-voiced, contains concrete metrics, avoids company names.
- `source_ledger_id` (string, required): backlink to the originating entry in `career_ledger.yaml`. Used by the fallback path to bridge Layer-1b failures into the existing semantic scorer.

**Initial pool:** 15 bullets covering Risk/Ops/Data, GTM/Growth, Workflow automation, and AI-agent/LLM engineering clusters. Committed as part of Task 0.

## Flow

### Layer-1a (existing call, small schema extension)

Today's `summarize_recipient` call produces structured icebreaker inputs (angle, evidence) but not the final opener prose — Layer-2 renders the opener. For Layer-1b to select a matching experience, it needs the actual opener text.

Change: extend Layer-1a's JSON output schema with a new field `icebreaker_text` — a ≤2-sentence finished opener written by Layer-1a, before Layer-2 runs. Layer-2 continues to render the full email and may refine the opener, but Layer-1b reads Layer-1a's `icebreaker_text` to decide the experience pairing.

Same model as today. Prompt gets one added line instructing it to produce the opener prose as well.

### Layer-1b (new)

A small LLM call that receives the finished icebreaker text and the full experience pool, returns the id of the best-matching experience.

**Input:**
- `icebreaker_text` (string): the opener Layer-1a just produced
- `experiences[]`: the full pool from `data/experience_bullets.json`
- Optional: recipient role + JD title for tie-breaking context (≤2 short fields)

**System prompt (tight):**
```
You pair a cold-email icebreaker with one pre-written experience bullet.

Rules:
- Pick the experience whose topic best matches what the icebreaker is about.
- Return only the id. No explanation.
- If nothing matches closely, return the experience you'd least regret using — do not refuse.

Output JSON schema: {"chosen_experience_id": "<id>"}
```

**User message:** icebreaker text + JSON-rendered experience list (id, tags, proof_line).

**Model:** `gpt-4o-mini` (or the cheapest JSON-mode-capable model the OpenAI client already supports). Temperature 0.2. Strict JSON output.

**Fallback triggers (any of these → run the legacy semantic scorer):**
- Malformed JSON
- `chosen_experience_id` not present in the pool
- API error / timeout (default 8s)
- Empty `icebreaker_text` or empty experience pool

On fallback, the legacy `_select_proof_point_semantic` runs against `career_ledger.yaml` as today and returns a raw ledger `action`. Because that string is not a hand-polished `proof_line`, Layer-2 switches to a **legacy prompt branch** that allows paraphrasing (the pre-redesign behavior). The branch is chosen by the `source` field returned from `select_experience`:

- `source == "llm"` → new Layer-2 prompt: verbatim placement, voice directive on
- `source == "fallback"` → legacy Layer-2 prompt: paraphrase allowed, voice directive still on

Keeping two Layer-2 prompt variants (selected by a single boolean) avoids conditional prompt-string mangling and keeps each branch's contract clean. A warning is logged on every fallback event so the rate is observable in `enrichment_fill_log.jsonl`.

### Layer-2 (prompt updated)

Receives: `icebreaker_text`, `proof_line` (either from Layer-1b or the fallback), recipient/JD context.

**Prompt change 1 — proof_line contract:**
```
The `proof_line` below is a pre-written sentence about your experience.
Place it in the body verbatim. You may adjust only tense or a pronoun.
Never paraphrase, rewrite, summarize, or wrap it in quotation marks.
Introduce it plainly — do not open with "Drawing on X", "That's why X",
"With that in mind X", or "Building on X". Let the sentence before it
set context, then drop the proof_line on its own line or its own sentence.
```

**Prompt change 2 — voice directive (applies to entire body, not just proof_line):**
```
Voice:
- Spartan and laconic. Short sentences. Concrete verbs.
- No "leveraging", "unifying", "empowering", "synergistic", "holistic".
- Break thoughts into sentences instead of stacked em-dash clauses.
- No cookie-cutter praise. No "Love your website", "Impressive work",
  "Amazing portfolio". If you compliment, it must be one specific
  non-obvious detail that proves you actually read the source.
- Close with a concrete ask. Not "I'd love to connect" or
  "Open to chatting?" — name what you want (15 minutes, a pointer to
  the right person, a quick opinion on X).
```

## File structure

**New:**
- `data/experience_bullets.json` — the curated pool (Task 0 drafted the initial 15)
- `experience_selector.py` — Layer-1b call + fallback dispatcher
  - `select_experience(icebreaker_text, recipient_ctx) -> {"proof_line": str, "source": "llm" | "fallback", "experience_id": str | None}`
  - Loads the pool once (module-level cache, hash-keyed for reload during tests)
  - Handles all fallback triggers
  - Logs selection decisions to `data/enrichment_fill_log.jsonl` alongside existing enrichment logs

**Modified:**
- `email_generator.py`:
  - `_generate_email_two_layer`: after Layer-1a completes, call `select_experience(icebreaker_text, …)` → pass returned `proof_line` into Layer-2. Remove the direct `_select_proof_point_semantic` call from the 2L path (semantic stays reachable only via the fallback inside `experience_selector`).
  - Layer-2 prompt text: add the proof_line contract and Voice blocks above.
- `tests/conftest.py`: extend existing autouse fixture to pin `EXPERIENCE_BULLETS_PATH` to a test fixture.
- `tests/fixtures/experience_bullets.test.json`: 3-entry canned pool for tests.

**Untouched:**
- `career_ledger.yaml`, `career_ledger.index.json`
- `_select_proof_point_semantic` in `email_generator.py` (reached only by fallback)
- Single-layer path and its personas

## Testing

**Unit — `tests/test_experience_selector.py`:**
1. Happy path: mocked LLM returns a valid id → `select_experience` returns the matching `proof_line` with `source="llm"`.
2. Malformed JSON → fallback path runs, returns semantic result with `source="fallback"`, warning logged.
3. Unknown id (not in pool) → fallback path runs.
4. Empty icebreaker → fallback path runs without calling the LLM.
5. Empty pool file → fallback path runs.
6. API timeout (mocked) → fallback path runs.
7. Pool file missing → raises at startup (fail loud, not per-call).

**Integration — `tests/test_email_drafter.py`:**
1. `test_two_layer_path_uses_llm_selector` — assert that for `hiring_manager` / `recruiter`, `select_experience` is called and its `proof_line` lands in the email body verbatim (exact substring match).
2. `test_two_layer_path_falls_back_on_selector_failure` — force `select_experience` to raise; assert the email still renders with a semantic-path proof point.
3. Layer-2 prompt contains the new Voice + proof_line-contract blocks (snapshot test on prompt assembly).

**Regression replay — manual, one-time:**
Re-run the 9 existing two-layer drafts through the new pipeline. Eyeball:
- Does each pick a more on-topic bullet than the previous semantic match?
- Does Layer-2 drop the proof_line verbatim (no `Drawing on "..."`, no quote wrapping)?
- Does the Voice directive reduce AI-tell phrasing in the surrounding body?

Replay results go into a short note at `docs/cold_email_video_analysis.md` (appended, not overwriting).

## Cost

One `gpt-4o-mini` JSON-mode call per two-layer email. ~300 input tokens (icebreaker + 15 bullets), ~30 output tokens. At current pricing this is ≤$0.0002 per email. Negligible.

## Rollout

1. Task 0: curate `data/experience_bullets.json` (done — 15 bullets drafted, committed alongside this spec).
2. Implement behind an env flag `USE_LLM_EXPERIENCE_SELECTOR` in `.env.example`, default `true`. When `false`, `_generate_email_two_layer` skips Layer-1b entirely and calls `_select_proof_point_semantic` directly, matching pre-redesign behavior. Single knob to roll back without reverting code.
3. Monitor `enrichment_fill_log.jsonl` after rollout — if fallback rate climbs above 10% across a batch, revisit the Layer-1b selector prompt before declaring stable.

## Open questions — resolved

- **Combined vs chained Layer-1 call?** Chained. Layer-1b sees the actual icebreaker text, not just inputs. Extra cost negligible. (Resolved 2026-04-20.)
- **Reuse `action` or new field?** New field `proof_line`, separate file from `career_ledger.yaml`. Author once, place verbatim. (Resolved 2026-04-20.)
- **Direction tagging (d1/d2)?** Dropped. Tags-only, informational. Selector LLM reads all bullets every call. (Resolved 2026-04-20.)
- **Should bullets name the company?** No. Replace with a short contextual descriptor ("a cross-border payments platform", "an early-stage consumer-health startup"). Unrecognizable names add friction. (Resolved 2026-04-20.)
