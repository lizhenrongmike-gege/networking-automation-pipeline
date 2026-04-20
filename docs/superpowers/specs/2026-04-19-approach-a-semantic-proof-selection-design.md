# Design — Approach A: Embeddings + Cached Sidecar for Career-Ledger Proof Selection

**Date:** 2026-04-19
**Status:** Approved for implementation. Primary design for semantic proof-line selection in the two-layer email drafter (`hiring_manager` / `recruiter` personas).
**Related:** Approach C (`2026-04-19-approach-c-llm-selector-design.md`) is a standalone alternative; this design is independent of it. The prior keyword-weighted handoff (`docs/superpowers/handoffs/2026-04-19-icebreaker-aware-ledger-selection-handoff.md`) is superseded by this design.

---

## 1. Problem

The proof line in two-layer drafts is selected from `career_ledger.yaml` using only the intersection of JD keywords with an achievement's `keywords_natural` tags. That ranking is blind to the icebreaker passage (recipient's `best_signal_quote`, `current_focus`, `inferred_challenge`), so the chosen achievement frequently sits on a different topic than the opener and the email reads as two unrelated halves.

A keyword-weighting fix was scoped but is brittle: it cannot bridge `"agent framework"` ↔ `"agentic workflow"` ↔ `"multi-agent chatbot"` without stemming, synonyms, and a growing stop-word list, and it still cannot compare *sentences* — only token overlap.

## 2. Goals and non-goals

**Goals**

- Pick an achievement that is semantically close to the icebreaker passage while remaining role-relevant.
- Keep per-email runtime cost ≈ $0 and added latency < 50 ms on a warm path.
- Fail loudly on stale or missing caches in code paths that need them; leave unrelated code paths unaffected.
- Preserve the legacy single-layer drafting path (`senior_ic` / `bridge_contact` / `bc_alumni`) unchanged.

**Non-goals**

- Changing Layer 1 or Layer 2 drafter prompts.
- Selecting multiple proofs (top-k) for follow-up emails.
- Training any model or fine-tuning embeddings.
- Replacing the keyword-intersection scoring — it remains, and is *blended* with semantic scoring.

## 3. Architecture overview

Three components:

1. **Indexer** — `scripts/build_ledger_index.py`, run offline. Reads the ledger, embeds each achievement, writes a JSON sidecar next to the ledger. Idempotent and hash-gated.
2. **Sidecar** — `career_ledger.index.json`, checked into git. One entry per achievement id; stores embedding + provenance (ledger hash, model, dim, build timestamp).
3. **Selector** — a lazy-loaded component inside `EmailGenerator`. First use in a two-layer draft triggers sidecar load + hash validation. Subsequent drafts reuse the in-memory index. The selector embeds the per-email icebreaker passage, cosine-ranks against cached vectors, blends with the existing JD-keyword score, and hands the top achievement to the existing formatter.

## 4. Data flow

### 4.1 Offline — `python scripts/build_ledger_index.py`

```
career_ledger.yaml
  ↓ read + sha256 hash the raw YAML bytes
  ↓ for each achievement (work_experience[*].achievements[*] and independent_projects[*].achievements[*]):
      summary_text = compose_summary(ach, company, role)
      vector       = openai.embeddings.create(
                        model="text-embedding-3-small",
                        input=summary_text,
                     ).data[0].embedding     # 1536 floats
  ↓ write sidecar atomically (tmp file + rename):
career_ledger.index.json
```

`compose_summary(ach, company, role)`:

```
"{role} at {company}. {action}. Outcome: {outcome}. Tools: {', '.join(method_list)}. Tags: {', '.join(keywords_natural)}."
```

Rationale: each surface carries different information — `action` is the bullet itself, `outcome` lands the result, `method` anchors the tools (critical for "does this apply to my Python/FastAPI role"), `keywords_natural` reinforces the thematic fingerprint. Concatenating them before embedding beats embedding the `action` alone.

Skip logic: if `career_ledger.index.json` exists, parse its `ledger_sha256`. If it matches the current ledger hash, exit 0 with `"up to date, skipping."`. Forces an explicit `--rebuild` flag to override. Reason: the script should be safe to run repeatedly (e.g. from a pre-commit hook) without silently re-spending API calls.

### 4.2 Runtime — per email, inside `_generate_email_two_layer`

```
# First call in this process triggers lazy load:
index = self._get_ledger_index()   # loads + validates hash; raises RuntimeError if missing/stale

passage = " ".join(filter(None, [
    bundle.best_signal_quote,
    bundle.current_focus,
    bundle.inferred_challenge,
]))

if passage.strip():
    ice_vec = self._embed_text(passage)       # one embedding call per email
    sem     = { e.id: cosine_sim(ice_vec, e.vec) for e in index.achievements }
    sem_max = max(sem.values())               # min-max normalize (min is floor at 0; cosine ≥ 0 for embed-3-small content pairs)
    sem_norm = { k: (v / sem_max if sem_max > 0 else 0.0) for k, v in sem.items() }
else:
    sem_norm = None   # empty passage (deterministic fallback bundle): skip semantic stage

# JD keyword score (existing logic, untouched in shape; returns dict[id -> int])
jd_raw = self._jd_keyword_scores(jd_data)
jd_max = max(jd_raw.values(), default=0)
jd_norm = { k: (v / jd_max if jd_max > 0 else 0.0) for k, v in jd_raw.items() }

if sem_norm is None:
    final = jd_norm                                         # legacy behavior when no passage
else:
    final = {k: _ALPHA * sem_norm.get(k, 0.0)
              + _BETA  * jd_norm.get(k, 0.0) for k in {*sem_norm, *jd_norm}}

top_id = max(final, key=final.get) if final else None
```

The top achievement is then formatted by the existing helper (strip leading "I ", lowercase first letter, prepend `"At {company}, I ..."`). Selection and formatting stay decoupled.

## 5. Sidecar schema

File: `career_ledger.index.json` (committed to git).

```json
{
  "schema_version": 1,
  "ledger_sha256": "<hex sha256 of career_ledger.yaml bytes>",
  "embedding_model": "text-embedding-3-small",
  "embedding_dim": 1536,
  "built_at": "2026-04-19T14:22:00Z",
  "achievements": [
    {
      "id": "autismgpt_1",
      "role": "GTM Engineer",
      "company": "AutismGPT",
      "summary_text": "GTM Engineer at AutismGPT. Lifted paid-to-active conversion... Tags: conversion, onboarding, Stripe, lifecycle...",
      "keywords_natural": ["conversion", "onboarding", "Stripe", "lifecycle", "email sequence", "retention", "activation", "GTM"],
      "embedding": [0.012, -0.044, ...]
    }
  ]
}
```

File size estimate: 40 × 1536 × ~8 chars/float ≈ 500 KB. JSON (not YAML) because a 1536-float array parses in ms with `json` but is slow and ugly in YAML.

## 6. Module constants

Add near the top of `email_generator.py`, alongside `CAREER_LEDGER_PATH`:

```python
CAREER_LEDGER_INDEX_PATH = os.getenv(
    "CAREER_LEDGER_INDEX_PATH",
    os.path.join(os.path.dirname(CAREER_LEDGER_PATH), "career_ledger.index.json"),
)
_EMBEDDING_MODEL   = "text-embedding-3-small"
_EMBEDDING_DIM     = 1536
_ALPHA             = 0.7   # semantic weight in blended score
_BETA              = 0.3   # JD-keyword weight in blended score
_INDEX_SCHEMA_VERSION = 1
```

Constants over env vars because tuning these is a code-review-worthy decision, not an ops-time knob. Exception: `CAREER_LEDGER_INDEX_PATH` mirrors the existing `CAREER_LEDGER_PATH` pattern so the sidecar follows the ledger wherever it is.

## 7. Indexer design — `scripts/build_ledger_index.py`

Responsibilities:

1. Load `career_ledger.yaml`; compute `sha256(raw_bytes)`.
2. If `career_ledger.index.json` exists and its `ledger_sha256` matches: print `"up to date, skipping."`, exit 0. Override with `--rebuild`.
3. Iterate every achievement under `work_experience[*].achievements[*]` and `independent_projects[*].achievements[*]`. For projects, use `project_name` as `role` and literal `"Independent"` as `company` (matches the convention in `_scored_achievements`).
4. Build `summary_text` via the §4.1 template. Embed via OpenAI (`text-embedding-3-small`).
5. Write sidecar atomically: serialize to `career_ledger.index.json.tmp`, `os.replace` to final path. Atomic write prevents a killed run from leaving a half-written sidecar that would pass JSON parse but fail hash validation.
6. Print summary: `"Indexed N achievements; total tokens=X; elapsed=Ys."`

CLI:

```
python scripts/build_ledger_index.py              # skip if up to date
python scripts/build_ledger_index.py --rebuild    # always re-embed
python scripts/build_ledger_index.py --dry-run    # compute hashes, no API calls
```

Exit codes: 0 success / skipped; 1 API error; 2 ledger parse error.

## 8. Loader design — lazy, inside `EmailGenerator`

In `__init__`: do **nothing** related to the index. `self._ledger_index: Optional[_LedgerIndex] = None`.

New method `_get_ledger_index(self) -> _LedgerIndex`:

- If `self._ledger_index` is set, return it.
- Otherwise:
  1. Read `career_ledger.yaml` bytes; compute sha256.
  2. Load `career_ledger.index.json`.
  3. Validate: `schema_version == 1`, `embedding_model == _EMBEDDING_MODEL`, `embedding_dim == _EMBEDDING_DIM`, `ledger_sha256 == computed_hash`.
  4. On any validation failure: `raise RuntimeError(f"Ledger index stale or missing. Run: python scripts/build_ledger_index.py. Detail: {reason}")`.
  5. Build an in-memory `_LedgerIndex` dataclass holding parallel lists: `ids: list[str]`, `companies: list[str]`, `achievements: list[dict]`, `keywords: list[set[str]]`, `vectors: list[list[float]]`. Cache on `self._ledger_index`.

Invocation: only the two-layer path (inside `_select_proof_point_semantic`, introduced in §9) calls `_get_ledger_index`. The legacy single-layer path never touches it.

## 9. Selector design — inside `email_generator.py`

Introduce two new private methods and modify one existing:

**`_embed_text(self, text: str) -> list[float]`** (new)
Single embedding call for the icebreaker passage. Uses `openai.embeddings.create(model=_EMBEDDING_MODEL, input=text)`. Returns a 1536-element `list[float]`. `text-embedding-3-small` returns unit vectors already, so raw cosine = dot product; no renormalization needed. Implemented with pure-Python math (no numpy dependency — 40×1536 dot products per email is sub-millisecond).

**`_jd_keyword_scores(self, jd_data: dict) -> dict[str, int]`** (new)
The JD-keyword half of the blend. Iterates achievements in the loaded `_LedgerIndex` (not `self.career_ledger` — the index is the runtime source of truth once it is loaded) and returns `{id: |jd_bag ∩ keywords_natural|}` for every achievement. The `jd_bag` is built the same way the legacy `_scored_achievements` builds it (`core_skills` + `domain_keywords` + `niche_tech_stack` + filtered `role_title` words). Achievements with zero intersection return 0 (not omitted) so the blended dict has uniform keys.

**`_format_proof_line(self, ach: dict, company: str) -> str`** (new, extracted from current `_select_proof_point` tail)
Signature: `(ach: dict, company: str) -> str`. Takes an achievement dict and its company string; returns the `"At {company}, I {action_clause}"` formatted sentence. All the existing logic (first-clause trimming, "I " stripping, lowercase first letter) moves here verbatim. Used by both `_select_proof_point_semantic` and legacy `_select_proof_point`.

**`_select_proof_point_semantic(self, jd_data: dict, bundle: RecipientInsightBundle) -> str`** (new)
Implements the §4.2 flow. Calls `_get_ledger_index()`, `_embed_text`, `_jd_keyword_scores`, blends with `_ALPHA` / `_BETA`, picks top id. Looks up the achievement + company from the index and calls `_format_proof_line`. On empty passage or embed failure, falls through to `self._select_proof_point(jd_data)` (no `extra_keywords`) — see §10.

**`_select_proof_point(self, jd_data: dict, extra_keywords=None) -> str`** (existing, retained)
Unchanged signature and external behavior. Its formatter tail is replaced by a call to `_format_proof_line`; its scoring body (`_scored_achievements`) is unchanged. Still used by the legacy single-layer path and as the fallback for the semantic path when the passage is empty or embedding fails.

**`_generate_email_two_layer` update**
Replace `achievement = self._select_proof_point(jd_data, extra_keywords=list(bundle.topical_overlap_keywords))` with `achievement = self._select_proof_point_semantic(jd_data, bundle)`.

The `bundle.topical_overlap_keywords` are no longer needed by the selector (the semantic stage does that job) and are dropped from the call. They remain on the bundle for any future use.

## 10. Error handling

| Condition | Location | Behavior |
|---|---|---|
| Sidecar file missing | `_get_ledger_index` | `RuntimeError` with rebuild instruction. Two-layer path only. |
| `ledger_sha256` mismatch | `_get_ledger_index` | Same `RuntimeError`. Never silently use stale vectors. |
| `schema_version` / `embedding_model` / `embedding_dim` mismatch | `_get_ledger_index` | Same `RuntimeError`. |
| Embedding API error at runtime | `_select_proof_point_semantic` | Catch, log once per process, fall through to `self._select_proof_point(jd_data)` (no `extra_keywords` — JD-only, legacy behavior). Do not raise. Do not block email generation. |
| Empty passage (deterministic Layer 1 fallback) | `_select_proof_point_semantic` | Skip semantic stage entirely; call `self._select_proof_point(jd_data)`. `_embed_text` is not invoked. |
| Achievement id in sidecar not found in current ledger | `_get_ledger_index` | Treat as hash mismatch (the hash check should already have caught this; this is belt-and-suspenders). Error. |

## 11. Files touched

| File | Change |
|---|---|
| `scripts/build_ledger_index.py` | **New.** Offline indexer (§7). |
| `career_ledger.index.json` | **New, generated, checked into git.** Sidecar (§5). Lives next to `career_ledger.yaml`. |
| `email_generator.py` | Add `CAREER_LEDGER_INDEX_PATH`, `_EMBEDDING_MODEL`, `_EMBEDDING_DIM`, `_ALPHA`, `_BETA`, `_INDEX_SCHEMA_VERSION` constants. Add `_LedgerIndex` dataclass (or `NamedTuple`). Add `_get_ledger_index`, `_embed_text`, `_select_proof_point_semantic`, `_format_proof_line` methods. Update `_generate_email_two_layer` to call the new selector. Legacy `_select_proof_point` and `_scored_achievements` unchanged in shape; formatter-tail extracted. |
| `tests/test_email_drafter.py` | ~7 new tests (§12). |
| `README.md` (or similar) | One paragraph: "After editing `career_ledger.yaml`, run `python scripts/build_ledger_index.py` and commit the regenerated `career_ledger.index.json`." |
| `.gitignore` | Ensure `career_ledger.index.json` is **not** ignored (it is checked in). |

## 12. Test plan

All tests live in `tests/test_email_drafter.py`. Use the existing `_make_generator()` fixture — because the index is lazy, the fixture is unaffected by default.

### 12.1 Unit — offline, no network

- `test_ledger_index_loader_rejects_missing_sidecar` — temporarily point `CAREER_LEDGER_INDEX_PATH` at a nonexistent file; assert `_get_ledger_index()` raises `RuntimeError` mentioning the rebuild command.
- `test_ledger_index_loader_rejects_hash_mismatch` — write a sidecar with a deliberately wrong `ledger_sha256`; assert `_get_ledger_index()` raises.
- `test_ledger_index_loader_rejects_model_mismatch` — write a valid sidecar but with `embedding_model: "text-embedding-3-large"`; assert raise.
- `test_cosine_sim_ranks_semantically_related_first` — synthetic 3-dim case: build an in-memory `_LedgerIndex` with three hand-crafted vectors, one obviously aligned with the query; assert the aligned id is ranked first.
- `test_blended_score_monotonic` — fix JD scores, vary semantic score up → final score goes up (and vice versa).
- `test_select_proof_point_semantic_empty_passage_uses_jd_only` — monkeypatch `_embed_text` to assert it is **not** called; empty bundle passage; verify fallback to `_select_proof_point`.
- `test_select_proof_point_semantic_embed_failure_falls_back` — monkeypatch `_embed_text` to raise; verify fallback to `_select_proof_point` and that email generation proceeds.

### 12.2 Integration — mocked embedding client

- `test_select_proof_point_semantic_picks_agent_bullet_over_kyc` — mock `_embed_text` to return a vector that the fixture index has pre-aligned with an agentic-AI achievement; include JD with some KYC keywords so the JD score pulls toward a risk bullet; assert blended winner is the agentic one (α=0.7 dominates).

### 12.3 Regression

- Full existing suite passes (the legacy single-layer path, plus every test that does not exercise `_generate_email_two_layer`, is not touched).

### 12.4 Opt-in live smoke (LLM-gated)

- `LLM_SMOKE=1 pytest -k semantic_proof_live` runs an actual embedding call on a fixed passage and verifies the returned vector has `shape == (1536,)` and non-zero norm. Off by default in CI.

## 13. Validation plan

1. Build the sidecar: `python scripts/build_ledger_index.py`. Inspect: file exists, contains N achievements equal to total in the ledger, every entry has a 1536-long embedding, `ledger_sha256` matches `sha256sum career_ledger.yaml`.
2. Run unit + regression: `pytest tests/test_email_drafter.py -v` → all green.
3. Smoke one selection by hand:
   ```
   python -c "
   from email_generator import EmailGenerator
   from email_generator import RecipientInsightBundle  # or construct inline
   g = EmailGenerator()
   bundle = RecipientInsightBundle(
       best_signal_quote='we just shipped an agent framework for document workflows',
       current_focus='scaling agentic extraction',
       inferred_challenge='cutting doc-review cycle time',
       # ...other required fields with benign defaults
   )
   jd = {'core_skills':['Python','FastAPI'], 'domain_keywords':['agents'], 'niche_tech_stack':[], 'role_title':'Founding Engineer'}
   print(g._select_proof_point_semantic(jd, bundle))
   "
   ```
   Expect a proof line from an agentic-AI bullet (eCloud `ecloud_2`, NuOnc `nuonc_1`, or Networking `networking_1/2`), **not** from KYC or e-commerce bullets.
4. Full E2E: `HM_ONLY=1 MAX_PER_PERSONA=10 MAX_TOTAL=10 python main.py`. Eyeball all 10 drafts: does each proof line share vocabulary with its icebreaker? Target: ≥ 8/10 pass manual review.
5. If < 8/10 pass, revisit `_ALPHA` (try 0.8) or the `compose_summary` template (e.g., weight `action` by duplicating it). Do not tune before seeing the first batch.

## 14. Out of scope

- Prompt changes to Layer 1 or Layer 2.
- Legacy single-layer path behavior changes.
- Top-k selection, multi-proof drafts.
- Prompt caching or provider-side cache optimization.
- Automatic sidecar rebuilding via pre-commit hook (recommended manually, not wired by this design).
- Migration tooling for future embedding-model bumps — when we upgrade past `text-embedding-3-small`, we bump `schema_version` to 2, update `_EMBEDDING_MODEL` / `_EMBEDDING_DIM`, and require a one-time `--rebuild`.

## 15. Suggested commit boundaries

1. `feat(email-drafter): add ledger-index schema and offline indexer script` — `scripts/build_ledger_index.py`, generated sidecar, no runtime wiring yet.
2. `feat(email-drafter): lazy-load ledger index with hash validation` — `_get_ledger_index`, `_LedgerIndex`, loader tests.
3. `feat(email-drafter): semantic proof selection with JD blend` — `_embed_text`, `_select_proof_point_semantic`, `_format_proof_line` extraction, wire into `_generate_email_two_layer`, remaining tests.
4. `docs: README note on rebuilding the ledger index` — rebuild instructions.

Each commit leaves the test suite green.

## 16. Reading order for implementer

1. This design.
2. `docs/superpowers/handoffs/2026-04-19-icebreaker-aware-ledger-selection-handoff.md` §2–§4 — the failure mode and historical context for scoring design.
3. `email_generator.py:313-378` — current `_scored_achievements` and `_select_proof_point` (the formatter tail gets extracted; the keyword scorer stays).
4. `email_generator.py:810-826` — current `_generate_email_two_layer` (call site updated here).
5. `tests/test_email_drafter.py` — the `_make_generator()` fixture at line ~109 and the existing `test_select_proof_point_*` tests for patterns to mirror.
6. `career_ledger.yaml` — confirm every achievement has a stable `id` before running the indexer; the schema makes `id` mandatory for this design to work.
