# Semantic Proof Selection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace keyword-only proof-line selection in the two-layer email drafter with a blended semantic-plus-keyword ranker backed by a cached, on-disk embedding index of the career ledger.

**Architecture:** Offline indexer (`scripts/build_ledger_index.py`) reads `career_ledger.yaml`, embeds every achievement with `text-embedding-3-small`, and writes a hash-gated JSON sidecar (`career_ledger.index.json`). At runtime, `EmailGenerator` lazy-loads the sidecar on first use from the two-layer path, embeds the icebreaker passage once per email, cosine-ranks against cached vectors, and blends with the existing JD-keyword intersection score (α=0.7 semantic, β=0.3 JD). Legacy single-layer path and all existing tests are untouched.

**Tech Stack:** Python 3, OpenAI SDK (`openai` — already a dep), `pydantic` (already), pure-Python vector math (no numpy), `pytest`.

**Source spec:** `docs/superpowers/specs/2026-04-19-approach-a-semantic-proof-selection-design.md`

---

## File Structure

| File | Purpose |
|---|---|
| `scripts/build_ledger_index.py` | **New.** Offline: reads `career_ledger.yaml`, embeds achievements, atomically writes sidecar. Hash-gated re-run. |
| `career_ledger.index.json` | **New, generated, checked into git.** Sidecar with schema version, ledger hash, embedding model, and per-achievement vectors + metadata. |
| `email_generator.py` | Add constants, `_LedgerIndex` dataclass, `_get_ledger_index` (lazy loader), `_embed_text`, `_jd_keyword_scores`, `_format_proof_line` (extracted from existing `_select_proof_point`), `_select_proof_point_semantic`. Update `_generate_email_two_layer` call site. |
| `tests/test_email_drafter.py` | ~8 new tests covering loader, scorer, blending, fallbacks, and integration. |
| `README.md` | One paragraph: rebuild the index after editing the ledger. |
| `requirements.txt` | Unchanged. |

Each task below is bounded: tests first, minimal impl, commit.

---

## Task 1: Add module-level constants and `_LedgerIndex` dataclass

**Files:**
- Modify: `email_generator.py` (around line 13, under existing `CAREER_LEDGER_PATH`)

- [ ] **Step 1: Write the failing test**

Add to `tests/test_email_drafter.py`:

```python
def test_module_constants_exported():
    import email_generator as eg
    assert eg._EMBEDDING_MODEL == "text-embedding-3-small"
    assert eg._EMBEDDING_DIM == 1536
    assert eg._ALPHA == 0.7
    assert eg._BETA == 0.3
    assert eg._INDEX_SCHEMA_VERSION == 1
    assert eg.CAREER_LEDGER_INDEX_PATH.endswith("career_ledger.index.json")


def test_ledger_index_dataclass_shape():
    from email_generator import _LedgerIndex
    idx = _LedgerIndex(
        ids=["a"], companies=["X"], achievements=[{}],
        keywords=[{"k"}], vectors=[[0.0] * 4],
    )
    assert idx.ids == ["a"]
    assert idx.vectors[0][0] == 0.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_email_drafter.py::test_module_constants_exported tests/test_email_drafter.py::test_ledger_index_dataclass_shape -v`
Expected: FAIL with AttributeError or ImportError.

- [ ] **Step 3: Write minimal implementation**

In `email_generator.py`, immediately after the existing `CAREER_LEDGER_PATH = os.getenv(...)` block (ends around line 16):

```python
CAREER_LEDGER_INDEX_PATH = os.getenv(
    "CAREER_LEDGER_INDEX_PATH",
    os.path.join(os.path.dirname(CAREER_LEDGER_PATH), "career_ledger.index.json"),
)

_EMBEDDING_MODEL = "text-embedding-3-small"
_EMBEDDING_DIM = 1536
_ALPHA = 0.7
_BETA = 0.3
_INDEX_SCHEMA_VERSION = 1


from dataclasses import dataclass, field


@dataclass
class _LedgerIndex:
    ids: list[str]
    companies: list[str]
    achievements: list[dict]
    keywords: list[set]
    vectors: list[list[float]]
```

(If `from dataclasses import dataclass` already exists higher in the file, don't re-import — just add it to the existing import. Otherwise put the `from dataclasses import dataclass` line at the top with the other imports and drop the duplicate.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_email_drafter.py::test_module_constants_exported tests/test_email_drafter.py::test_ledger_index_dataclass_shape -v`
Expected: both PASS.

- [ ] **Step 5: Run full existing suite to ensure no regression**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all existing tests still pass.

- [ ] **Step 6: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add index-related constants and _LedgerIndex dataclass"
```

---

## Task 2: Offline indexer — pure helpers (`compose_summary`, `sha256_of_file`)

**Files:**
- Create: `scripts/build_ledger_index.py`
- Test: `tests/test_build_ledger_index.py` (new)

- [ ] **Step 1: Write the failing test**

Create `tests/test_build_ledger_index.py`:

```python
import hashlib
import os
import tempfile


def test_compose_summary_includes_all_surfaces():
    from scripts.build_ledger_index import compose_summary
    ach = {
        "action": "Shipped an agent framework.",
        "outcome": "Cut review time 50%.",
        "method": ["LangGraph", "Python"],
        "keywords_natural": ["agent", "LLM"],
    }
    text = compose_summary(ach, role="GTM Eng", company="Acme")
    assert "GTM Eng at Acme" in text
    assert "Shipped an agent framework" in text
    assert "Cut review time 50%" in text
    assert "LangGraph, Python" in text
    assert "agent, LLM" in text


def test_compose_summary_handles_missing_fields():
    from scripts.build_ledger_index import compose_summary
    ach = {"action": "Did a thing.", "outcome": "", "method": [], "keywords_natural": []}
    text = compose_summary(ach, role="R", company="C")
    assert "R at C" in text
    assert "Did a thing" in text


def test_sha256_of_file_is_stable():
    from scripts.build_ledger_index import sha256_of_file
    with tempfile.NamedTemporaryFile(delete=False, suffix=".yaml") as f:
        f.write(b"hello world")
        path = f.name
    try:
        h = sha256_of_file(path)
        assert h == hashlib.sha256(b"hello world").hexdigest()
    finally:
        os.unlink(path)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_build_ledger_index.py -v`
Expected: FAIL with ModuleNotFoundError for `scripts.build_ledger_index`.

- [ ] **Step 3: Write minimal implementation**

Create `scripts/build_ledger_index.py`:

```python
"""Build the on-disk semantic index for the career ledger.

Reads career_ledger.yaml, embeds every achievement's summary text with
text-embedding-3-small, and atomically writes career_ledger.index.json
next to the ledger. Hash-gated: a no-op if the ledger hasn't changed.

Run:
    python scripts/build_ledger_index.py            # skip if up to date
    python scripts/build_ledger_index.py --rebuild  # always re-embed
    python scripts/build_ledger_index.py --dry-run  # no API calls
"""

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone

import yaml


def sha256_of_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compose_summary(ach: dict, role: str, company: str) -> str:
    action = (ach.get("action") or "").strip().rstrip(".")
    outcome = (ach.get("outcome") or "").strip().rstrip(".")
    method_list = ach.get("method") or []
    if isinstance(method_list, str):
        method_list = [m.strip() for m in method_list.split(",")]
    kws = ach.get("keywords_natural") or []
    parts = [f"{role} at {company}."]
    if action:
        parts.append(f"{action}.")
    if outcome:
        parts.append(f"Outcome: {outcome}.")
    if method_list:
        parts.append(f"Tools: {', '.join(method_list)}.")
    if kws:
        parts.append(f"Tags: {', '.join(kws)}.")
    return " ".join(parts)
```

Make `scripts/` importable (create `scripts/__init__.py` if missing):

```bash
touch scripts/__init__.py  # only if it doesn't already exist
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_build_ledger_index.py -v`
Expected: all three tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/build_ledger_index.py scripts/__init__.py tests/test_build_ledger_index.py
git commit -m "feat(email-drafter): add summary + hash helpers for ledger indexer"
```

---

## Task 3: Offline indexer — iteration and sidecar writer (dry-run path)

**Files:**
- Modify: `scripts/build_ledger_index.py`
- Test: `tests/test_build_ledger_index.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_build_ledger_index.py`:

```python
import json


def test_iter_achievements_covers_work_and_projects(tmp_path):
    from scripts.build_ledger_index import iter_achievements
    ledger = {
        "work_experience": [
            {"role": "R1", "company": "C1", "achievements": [
                {"id": "w1", "action": "a", "keywords_natural": ["k"]},
            ]},
        ],
        "independent_projects": [
            {"project_name": "P1", "achievements": [
                {"id": "p1", "action": "b", "keywords_natural": []},
            ]},
        ],
    }
    entries = list(iter_achievements(ledger))
    assert len(entries) == 2
    roles = [e[0] for e in entries]
    companies = [e[1] for e in entries]
    ids = [e[2]["id"] for e in entries]
    assert "R1" in roles and "P1" in roles
    assert "C1" in companies and "Independent" in companies
    assert {"w1", "p1"} == set(ids)


def test_build_sidecar_dry_run_writes_no_api(tmp_path, monkeypatch):
    from scripts.build_ledger_index import build_sidecar

    ledger_path = tmp_path / "ledger.yaml"
    ledger_path.write_text(
        "work_experience:\n"
        "- role: R1\n"
        "  company: C1\n"
        "  achievements:\n"
        "  - id: w1\n"
        "    action: Did a thing.\n"
        "    outcome: It worked.\n"
        "    method: [Python]\n"
        "    keywords_natural: [thing]\n"
        "independent_projects: []\n"
    )
    index_path = tmp_path / "ledger.index.json"

    # Dry run: no embed() call, but sidecar is still written with zero vectors.
    build_sidecar(
        ledger_path=str(ledger_path),
        index_path=str(index_path),
        embed_fn=None,  # dry run
        rebuild=False,
    )

    assert index_path.exists()
    data = json.loads(index_path.read_text())
    assert data["schema_version"] == 1
    assert data["embedding_model"] == "text-embedding-3-small"
    assert data["embedding_dim"] == 1536
    assert len(data["achievements"]) == 1
    entry = data["achievements"][0]
    assert entry["id"] == "w1"
    assert entry["company"] == "C1"
    assert entry["role"] == "R1"
    assert "Did a thing" in entry["summary_text"]
    assert entry["embedding"] == [0.0] * 1536  # dry-run placeholder
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_build_ledger_index.py -v`
Expected: `iter_achievements` / `build_sidecar` undefined → FAIL.

- [ ] **Step 3: Write minimal implementation**

Append to `scripts/build_ledger_index.py`:

```python
def iter_achievements(ledger: dict):
    """Yield (role, company, achievement_dict) tuples in ledger order."""
    for role_entry in ledger.get("work_experience", []) or []:
        role = role_entry.get("role", "")
        company = role_entry.get("company", "")
        for ach in role_entry.get("achievements", []) or []:
            yield role, company, ach
    for proj in ledger.get("independent_projects", []) or []:
        role = proj.get("project_name", "")
        for ach in proj.get("achievements", []) or []:
            yield role, "Independent", ach


def build_sidecar(ledger_path: str, index_path: str, embed_fn, rebuild: bool) -> dict:
    """Build the sidecar and write it atomically. Returns the serialized dict.

    embed_fn: callable(str) -> list[float] of length _EMBEDDING_DIM.
              If None, emits zero vectors (dry run).
    rebuild:  if False and the sidecar's ledger_sha256 matches the ledger,
              skip rewriting and return the existing payload.
    """
    _EMBEDDING_DIM = 1536
    _EMBEDDING_MODEL = "text-embedding-3-small"
    _SCHEMA = 1

    ledger_hash = sha256_of_file(ledger_path)
    if not rebuild and os.path.exists(index_path):
        try:
            existing = json.loads(open(index_path).read())
            if existing.get("ledger_sha256") == ledger_hash \
                    and existing.get("schema_version") == _SCHEMA \
                    and existing.get("embedding_model") == _EMBEDDING_MODEL:
                print("up to date, skipping.")
                return existing
        except Exception:
            pass

    with open(ledger_path, "r", encoding="utf-8") as f:
        ledger = yaml.safe_load(f)

    achievements_out = []
    for role, company, ach in iter_achievements(ledger):
        summary = compose_summary(ach, role=role, company=company)
        vec = embed_fn(summary) if embed_fn is not None else [0.0] * _EMBEDDING_DIM
        if len(vec) != _EMBEDDING_DIM:
            raise RuntimeError(
                f"Embedding returned dim={len(vec)}, expected {_EMBEDDING_DIM}"
            )
        achievements_out.append({
            "id": ach.get("id", ""),
            "role": role,
            "company": company,
            "summary_text": summary,
            "keywords_natural": list(ach.get("keywords_natural", []) or []),
            "embedding": vec,
        })

    payload = {
        "schema_version": _SCHEMA,
        "ledger_sha256": ledger_hash,
        "embedding_model": _EMBEDDING_MODEL,
        "embedding_dim": _EMBEDDING_DIM,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "achievements": achievements_out,
    }

    tmp_path = index_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    os.replace(tmp_path, index_path)
    return payload
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_build_ledger_index.py -v`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/build_ledger_index.py tests/test_build_ledger_index.py
git commit -m "feat(email-drafter): iterate ledger and write sidecar atomically"
```

---

## Task 4: Offline indexer — CLI entrypoint wired to OpenAI

**Files:**
- Modify: `scripts/build_ledger_index.py`

- [ ] **Step 1: Add CLI entrypoint (no test — smoke-tested manually)**

Append to `scripts/build_ledger_index.py`:

```python
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", action="store_true",
                        help="Force re-embed even if ledger hash matches.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Skip API calls; write zero-vector sidecar.")
    args = parser.parse_args(argv)

    # Import lazily so tests don't need OPENAI_API_KEY.
    import sys as _sys
    _sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from email_generator import (
        CAREER_LEDGER_PATH,
        CAREER_LEDGER_INDEX_PATH,
        _EMBEDDING_MODEL,
    )

    if args.dry_run:
        embed_fn = None
    else:
        from openai import OpenAI
        client = OpenAI()
        def embed_fn(text: str) -> list[float]:
            resp = client.embeddings.create(model=_EMBEDDING_MODEL, input=text)
            return resp.data[0].embedding

    t0 = time.time()
    payload = build_sidecar(
        ledger_path=CAREER_LEDGER_PATH,
        index_path=CAREER_LEDGER_INDEX_PATH,
        embed_fn=embed_fn,
        rebuild=args.rebuild,
    )
    n = len(payload.get("achievements", []))
    print(f"Indexed {n} achievements in {time.time() - t0:.1f}s -> {CAREER_LEDGER_INDEX_PATH}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Smoke test dry run**

Run: `python scripts/build_ledger_index.py --dry-run`
Expected: Prints `Indexed N achievements...` with N > 0. File `career_ledger.index.json` exists at the path pointed to by `CAREER_LEDGER_INDEX_PATH`.

Verify:

```bash
python3 -c "import json; d=json.load(open('/Users/lizhenrong/Downloads/resume_tailoring_skill/career_ledger/career_ledger.index.json')); print(len(d['achievements']), d['achievements'][0]['id'])"
```

Expected: prints a count (should be roughly 30–45 given current ledger) and an id like `autismgpt_1`.

- [ ] **Step 3: Run the real indexer (costs ~$0.0005 in API calls)**

Run: `python scripts/build_ledger_index.py --rebuild`
Expected: `Indexed N achievements in ~30s`. Sidecar updated with non-zero embeddings.

Sanity check: embeddings should be 1536 floats, non-zero norm.

```bash
python3 -c "
import json, math
d = json.load(open('/Users/lizhenrong/Downloads/resume_tailoring_skill/career_ledger/career_ledger.index.json'))
v = d['achievements'][0]['embedding']
print('dim:', len(v), 'norm:', math.sqrt(sum(x*x for x in v)))
"
```

Expected: `dim: 1536  norm: ~1.0` (text-embedding-3-small returns unit vectors).

- [ ] **Step 4: Commit (sidecar committed as artifact)**

```bash
git add scripts/build_ledger_index.py
# Note: the sidecar lives outside the repo (it's at /Users/lizhenrong/Downloads/resume_tailoring_skill/...).
# If the ledger is moved into the repo later, also commit career_ledger.index.json.
git commit -m "feat(email-drafter): add CLI entrypoint for ledger indexer"
```

---

## Task 5: Lazy sidecar loader with hash validation

**Files:**
- Modify: `email_generator.py`
- Test: `tests/test_email_drafter.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_email_drafter.py`:

```python
import json as _json
import hashlib as _hashlib
from pathlib import Path as _Path


def _write_fake_sidecar(path, ledger_path, *, model="text-embedding-3-small",
                       dim=1536, schema=1, bogus_hash=False):
    ledger_bytes = open(ledger_path, "rb").read()
    ledger_hash = _hashlib.sha256(ledger_bytes).hexdigest()
    if bogus_hash:
        ledger_hash = "0" * 64
    payload = {
        "schema_version": schema,
        "ledger_sha256": ledger_hash,
        "embedding_model": model,
        "embedding_dim": dim,
        "built_at": "2026-04-19T00:00:00+00:00",
        "achievements": [{
            "id": "dummy_1", "role": "R", "company": "C",
            "summary_text": "s", "keywords_natural": ["k"],
            "embedding": [0.0] * dim,
        }],
    }
    _Path(path).write_text(_json.dumps(payload))


def test_get_ledger_index_raises_when_missing(tmp_path, monkeypatch):
    from email_generator import EmailGenerator
    import email_generator as eg
    monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", str(tmp_path / "nope.json"))
    gen = EmailGenerator()
    import pytest
    with pytest.raises(RuntimeError, match="build_ledger_index"):
        gen._get_ledger_index()


def test_get_ledger_index_raises_on_hash_mismatch(tmp_path, monkeypatch):
    from email_generator import EmailGenerator, CAREER_LEDGER_PATH
    import email_generator as eg
    sidecar = tmp_path / "idx.json"
    _write_fake_sidecar(sidecar, CAREER_LEDGER_PATH, bogus_hash=True)
    monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", str(sidecar))
    gen = EmailGenerator()
    import pytest
    with pytest.raises(RuntimeError, match="stale"):
        gen._get_ledger_index()


def test_get_ledger_index_raises_on_model_mismatch(tmp_path, monkeypatch):
    from email_generator import EmailGenerator, CAREER_LEDGER_PATH
    import email_generator as eg
    sidecar = tmp_path / "idx.json"
    _write_fake_sidecar(sidecar, CAREER_LEDGER_PATH, model="text-embedding-3-large")
    monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", str(sidecar))
    gen = EmailGenerator()
    import pytest
    with pytest.raises(RuntimeError, match="stale|model"):
        gen._get_ledger_index()


def test_get_ledger_index_loads_and_memoizes(tmp_path, monkeypatch):
    from email_generator import EmailGenerator, CAREER_LEDGER_PATH
    import email_generator as eg
    sidecar = tmp_path / "idx.json"
    _write_fake_sidecar(sidecar, CAREER_LEDGER_PATH)
    monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", str(sidecar))
    gen = EmailGenerator()
    idx1 = gen._get_ledger_index()
    idx2 = gen._get_ledger_index()
    assert idx1 is idx2  # memoized
    assert idx1.ids == ["dummy_1"]
    assert idx1.companies == ["C"]
    assert len(idx1.vectors[0]) == 1536
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_email_drafter.py -k get_ledger_index -v`
Expected: all FAIL with AttributeError (`_get_ledger_index` missing).

- [ ] **Step 3: Write minimal implementation**

In `email_generator.py`:

1. At the top of `EmailGenerator.__init__`, after the ledger is loaded, add:

```python
        self._ledger_index: _LedgerIndex | None = None
```

2. Add the loader method inside the class (below `__init__`, above `_scored_achievements`):

```python
    # ─── Ledger index (lazy) ────────────────────────────────────────────────
    def _get_ledger_index(self) -> _LedgerIndex:
        if self._ledger_index is not None:
            return self._ledger_index

        reason = None
        if not os.path.exists(CAREER_LEDGER_INDEX_PATH):
            reason = f"sidecar not found at {CAREER_LEDGER_INDEX_PATH}"
        else:
            try:
                with open(CAREER_LEDGER_INDEX_PATH, "r", encoding="utf-8") as f:
                    payload = json.load(f)
            except Exception as e:
                reason = f"sidecar unreadable: {e}"
                payload = None

            if reason is None:
                import hashlib
                with open(CAREER_LEDGER_PATH, "rb") as f:
                    ledger_hash = hashlib.sha256(f.read()).hexdigest()
                if payload.get("schema_version") != _INDEX_SCHEMA_VERSION:
                    reason = "schema version mismatch"
                elif payload.get("embedding_model") != _EMBEDDING_MODEL:
                    reason = f"model mismatch (expected {_EMBEDDING_MODEL}, got {payload.get('embedding_model')})"
                elif payload.get("embedding_dim") != _EMBEDDING_DIM:
                    reason = f"dim mismatch (expected {_EMBEDDING_DIM}, got {payload.get('embedding_dim')})"
                elif payload.get("ledger_sha256") != ledger_hash:
                    reason = "stale sidecar (ledger hash mismatch)"

        if reason is not None:
            raise RuntimeError(
                f"Ledger index stale or missing: {reason}. "
                f"Run: python scripts/build_ledger_index.py"
            )

        ids, companies, achs, kws, vecs = [], [], [], [], []
        for entry in payload["achievements"]:
            ids.append(entry["id"])
            companies.append(entry["company"])
            achs.append(entry)  # keep the whole entry for formatter access
            kws.append({k.lower() for k in entry.get("keywords_natural", [])})
            vecs.append(entry["embedding"])
        self._ledger_index = _LedgerIndex(
            ids=ids, companies=companies, achievements=achs,
            keywords=kws, vectors=vecs,
        )
        return self._ledger_index
```

(Ensure `import json` exists near the top of the file — it's already there.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_email_drafter.py -k get_ledger_index -v`
Expected: all 4 PASS.

- [ ] **Step 5: Run full existing suite**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all tests PASS (legacy tests unaffected — loader is lazy).

- [ ] **Step 6: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): lazy-load ledger index with hash validation"
```

---

## Task 6: Extract `_format_proof_line` from `_select_proof_point`

**Files:**
- Modify: `email_generator.py` (lines 341–380 area)
- Test: `tests/test_email_drafter.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_email_drafter.py`:

```python
def test_format_proof_line_strips_leading_I_and_prefixes():
    gen = _make_generator()
    ach = {"action": "I led a migration; it went well."}
    out = gen._format_proof_line(ach, company="Acme")
    assert out == "At Acme, I led a migration"


def test_format_proof_line_lowercases_first_letter():
    gen = _make_generator()
    ach = {"action": "Led a migration."}
    out = gen._format_proof_line(ach, company="Acme")
    assert out == "At Acme, I led a migration"


def test_format_proof_line_empty_action_returns_empty():
    gen = _make_generator()
    assert gen._format_proof_line({"action": ""}, company="Acme") == ""
    assert gen._format_proof_line({}, company="Acme") == ""
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_email_drafter.py -k format_proof_line -v`
Expected: FAIL (`_format_proof_line` missing).

- [ ] **Step 3: Refactor — extract the formatter**

In `email_generator.py`, current `_select_proof_point` body:

```python
    def _select_proof_point(self, jd_data: dict, extra_keywords=None) -> str:
        scored = self._scored_achievements(jd_data, extra_keywords=extra_keywords)
        if scored:
            _, _, company, ach = scored[0]
        else:
            work = self.career_ledger.get('work_experience', [])
            if not work or not work[0].get('achievements'):
                return ""
            company = work[0].get('company', '')
            ach = work[0]['achievements'][0]

        action = (ach.get('action') or '').strip()
        if not action:
            return ""

        # Take first independent clause (up to first period or semicolon)
        stop_idx = len(action)
        for sep in ('. ', '; '):
            idx = action.find(sep)
            if idx != -1 and idx < stop_idx:
                stop_idx = idx
        sentence = action[:stop_idx].rstrip('.; ').strip()

        # Drop leading "I " if present so we can prepend uniformly
        low = sentence.lower()
        if low.startswith('i '):
            sentence = sentence[2:]
        # Lowercase first letter so "At X, Led..." reads as "At X, I led..."
        if sentence and sentence[0].isupper():
            sentence = sentence[0].lower() + sentence[1:]

        return f"At {company}, I {sentence}"
```

Replace with:

```python
    def _format_proof_line(self, ach: dict, company: str) -> str:
        action = (ach.get('action') or '').strip()
        if not action:
            return ""
        stop_idx = len(action)
        for sep in ('. ', '; '):
            idx = action.find(sep)
            if idx != -1 and idx < stop_idx:
                stop_idx = idx
        sentence = action[:stop_idx].rstrip('.; ').strip()
        low = sentence.lower()
        if low.startswith('i '):
            sentence = sentence[2:]
        if sentence and sentence[0].isupper():
            sentence = sentence[0].lower() + sentence[1:]
        return f"At {company}, I {sentence}"

    def _select_proof_point(self, jd_data: dict, extra_keywords=None) -> str:
        scored = self._scored_achievements(jd_data, extra_keywords=extra_keywords)
        if scored:
            _, _, company, ach = scored[0]
        else:
            work = self.career_ledger.get('work_experience', [])
            if not work or not work[0].get('achievements'):
                return ""
            company = work[0].get('company', '')
            ach = work[0]['achievements'][0]
        return self._format_proof_line(ach, company)
```

- [ ] **Step 4: Run tests**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all PASS — new tests pass, existing `_select_proof_point` tests still pass (output unchanged).

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "refactor(email-drafter): extract _format_proof_line from _select_proof_point"
```

---

## Task 7: `_jd_keyword_scores` over the loaded index

**Files:**
- Modify: `email_generator.py`
- Test: `tests/test_email_drafter.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_email_drafter.py`:

```python
def test_jd_keyword_scores_intersection_counts(tmp_path, monkeypatch):
    from email_generator import EmailGenerator, CAREER_LEDGER_PATH
    import email_generator as eg

    # Build a fake sidecar with 2 achievements w/ known keyword sets.
    sidecar = tmp_path / "idx.json"
    import hashlib as _h, json as _j
    ledger_hash = _h.sha256(open(CAREER_LEDGER_PATH, "rb").read()).hexdigest()
    _j.dump({
        "schema_version": 1,
        "ledger_sha256": ledger_hash,
        "embedding_model": "text-embedding-3-small",
        "embedding_dim": 1536,
        "built_at": "2026-04-19T00:00:00+00:00",
        "achievements": [
            {"id": "a1", "role": "R", "company": "C",
             "summary_text": "", "keywords_natural": ["python", "api"],
             "embedding": [0.0] * 1536},
            {"id": "a2", "role": "R", "company": "C",
             "summary_text": "", "keywords_natural": ["marketing"],
             "embedding": [0.0] * 1536},
        ],
    }, open(sidecar, "w"))
    monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", str(sidecar))
    gen = EmailGenerator()

    jd = {"core_skills": ["Python", "API"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    scores = gen._jd_keyword_scores(jd)
    assert scores == {"a1": 2, "a2": 0}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_email_drafter.py::test_jd_keyword_scores_intersection_counts -v`
Expected: FAIL (`_jd_keyword_scores` missing).

- [ ] **Step 3: Write minimal implementation**

In `email_generator.py`, inside `EmailGenerator`, add above `_scored_achievements`:

```python
    def _jd_keyword_scores(self, jd_data: dict) -> dict[str, int]:
        jd_keywords = set()
        for field in ('core_skills', 'domain_keywords', 'niche_tech_stack'):
            for kw in jd_data.get(field, []) or []:
                jd_keywords.add(kw.lower().strip())
        for word in (jd_data.get('role_title', '') or '').lower().split():
            if word not in ('senior', 'junior', 'lead', 'the', 'a', 'an',
                            'of', 'at', 'for', 'and', 'in'):
                jd_keywords.add(word)

        idx = self._get_ledger_index()
        return {
            aid: len(jd_keywords & kws)
            for aid, kws in zip(idx.ids, idx.keywords)
        }
```

- [ ] **Step 4: Run test**

Run: `pytest tests/test_email_drafter.py::test_jd_keyword_scores_intersection_counts -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add _jd_keyword_scores over loaded index"
```

---

## Task 8: Cosine similarity helper and `_embed_text`

**Files:**
- Modify: `email_generator.py`
- Test: `tests/test_email_drafter.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_email_drafter.py`:

```python
def test_cosine_sim_orthogonal_vectors():
    from email_generator import _cosine_sim
    assert _cosine_sim([1.0, 0.0], [0.0, 1.0]) == 0.0


def test_cosine_sim_identical_unit_vectors():
    from email_generator import _cosine_sim
    import math
    v = [1.0 / math.sqrt(2), 1.0 / math.sqrt(2)]
    assert abs(_cosine_sim(v, v) - 1.0) < 1e-9


def test_cosine_sim_handles_zero_vector():
    from email_generator import _cosine_sim
    assert _cosine_sim([0.0, 0.0], [1.0, 0.0]) == 0.0


def test_embed_text_calls_openai_with_expected_args(monkeypatch):
    from email_generator import EmailGenerator
    import email_generator as eg
    captured = {}

    class _FakeResp:
        class _Item:
            embedding = [0.1] * 1536
        data = [_Item()]

    class _FakeEmbeddings:
        def create(self, **kwargs):
            captured.update(kwargs)
            return _FakeResp()

    class _FakeClient:
        embeddings = _FakeEmbeddings()

    monkeypatch.setattr(eg, "client", _FakeClient())
    gen = EmailGenerator()
    vec = gen._embed_text("hello world")
    assert vec == [0.1] * 1536
    assert captured["model"] == "text-embedding-3-small"
    assert captured["input"] == "hello world"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_email_drafter.py -k "cosine_sim or embed_text" -v`
Expected: FAIL.

- [ ] **Step 3: Write minimal implementation**

In `email_generator.py`:

1. Add module-level helper near the other private helpers (e.g. above `EmailGenerator`):

```python
import math


def _cosine_sim(a: list[float], b: list[float]) -> float:
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / math.sqrt(na * nb)
```

(If `import math` is already at the top of the file, don't re-import.)

2. Add the embed method inside `EmailGenerator`:

```python
    def _embed_text(self, text: str) -> list[float]:
        resp = client.embeddings.create(model=_EMBEDDING_MODEL, input=text)
        return list(resp.data[0].embedding)
```

- [ ] **Step 4: Run tests**

Run: `pytest tests/test_email_drafter.py -k "cosine_sim or embed_text" -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add cosine similarity and _embed_text helpers"
```

---

## Task 9: `_select_proof_point_semantic` — blended scoring + fallbacks

**Files:**
- Modify: `email_generator.py`
- Test: `tests/test_email_drafter.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_email_drafter.py`:

```python
def _fake_bundle(quote="", focus="", challenge=""):
    from email_generator import RecipientInsightBundle
    return RecipientInsightBundle.model_validate({
        "best_signal": "post_quote",
        "best_signal_quote": quote,
        "best_signal_source": "fixture",
        "current_focus": focus,
        "inferred_challenge": challenge,
        "topical_overlap_keywords": [],
        "relevant_experience": [],
        "hiring_signal": None,
    })


def _install_fixture_index(gen, monkeypatch, entries):
    """entries: list of (id, company, action, keywords, vector)."""
    from email_generator import _LedgerIndex
    gen._ledger_index = _LedgerIndex(
        ids=[e[0] for e in entries],
        companies=[e[1] for e in entries],
        achievements=[{"id": e[0], "role": "R", "company": e[1],
                       "summary_text": "", "keywords_natural": list(e[3]),
                       "action": e[2], "embedding": e[4]}
                      for e in entries],
        keywords=[{k.lower() for k in e[3]} for e in entries],
        vectors=[e[4] for e in entries],
    )


def test_semantic_selector_picks_semantically_closest(monkeypatch):
    gen = _make_generator()
    # Two achievements. Vector aligned with ice_vec wins when JD scores tie.
    _install_fixture_index(gen, monkeypatch, entries=[
        ("a1", "AgentCo", "Shipped an agent framework.",
         {"agent", "python"}, [1.0, 0.0, 0.0]),
        ("a2", "RiskCo", "Adjudicated KYC cases.",
         {"kyc", "python"}, [0.0, 1.0, 0.0]),
    ])
    monkeypatch.setattr(gen, "_embed_text", lambda text: [1.0, 0.0, 0.0])

    jd = {"core_skills": ["Python"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    bundle = _fake_bundle(quote="agent framework for document workflows")
    out = gen._select_proof_point_semantic(jd, bundle)
    assert "AgentCo" in out and "agent framework" in out


def test_semantic_selector_empty_passage_falls_back_to_jd(monkeypatch):
    gen = _make_generator()
    _install_fixture_index(gen, monkeypatch, entries=[
        ("a1", "AgentCo", "Shipped an agent framework.",
         {"agent"}, [1.0, 0.0, 0.0]),
    ])
    # Guard: _embed_text must NOT be called on empty passage.
    def boom(_): raise AssertionError("embed should not be called on empty passage")
    monkeypatch.setattr(gen, "_embed_text", boom)

    bundle = _fake_bundle()  # all empty
    jd = {"core_skills": ["python"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    # Populate the career_ledger so the legacy fallback can produce a proof.
    gen.career_ledger = {"work_experience": [{
        "role": "R", "company": "AgentCo",
        "achievements": [{"action": "Shipped an agent framework.",
                          "keywords_natural": ["agent", "python"]}],
    }], "independent_projects": []}
    out = gen._select_proof_point_semantic(jd, bundle)
    assert "AgentCo" in out


def test_semantic_selector_embed_failure_falls_back(monkeypatch):
    gen = _make_generator()
    _install_fixture_index(gen, monkeypatch, entries=[
        ("a1", "AgentCo", "Shipped an agent framework.",
         {"agent", "python"}, [1.0, 0.0, 0.0]),
    ])
    def boom(_text): raise RuntimeError("embedding API down")
    monkeypatch.setattr(gen, "_embed_text", boom)

    gen.career_ledger = {"work_experience": [{
        "role": "R", "company": "AgentCo",
        "achievements": [{"action": "Shipped an agent framework.",
                          "keywords_natural": ["python"]}],
    }], "independent_projects": []}
    jd = {"core_skills": ["python"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    bundle = _fake_bundle(quote="some passage")
    out = gen._select_proof_point_semantic(jd, bundle)
    assert "AgentCo" in out   # fell back; legacy scorer produced a result


def test_semantic_selector_blend_weights_applied(monkeypatch):
    """JD hits for a2 vs a semantic hit for a1. With α=0.7 (semantic),
    the perfect semantic match (sem_norm=1.0) beats the perfect JD match (jd_norm=1.0)
    when the gap on the other side is big enough; with these numbers a1 wins."""
    gen = _make_generator()
    _install_fixture_index(gen, monkeypatch, entries=[
        ("a1", "SemCo", "Aligned with passage.",
         set(), [1.0, 0.0, 0.0]),
        ("a2", "JdCo", "Aligned with JD.",
         {"python"}, [0.0, 1.0, 0.0]),
    ])
    monkeypatch.setattr(gen, "_embed_text", lambda text: [1.0, 0.0, 0.0])
    # sem_norm: a1=1.0, a2=0.0
    # jd_norm: a1=0.0, a2=1.0
    # final:   a1=0.7 * 1.0 = 0.7; a2=0.3 * 1.0 = 0.3 → a1 wins.
    jd = {"core_skills": ["python"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    bundle = _fake_bundle(quote="passage")
    out = gen._select_proof_point_semantic(jd, bundle)
    assert "SemCo" in out
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_email_drafter.py -k semantic_selector -v`
Expected: all FAIL.

- [ ] **Step 3: Write minimal implementation**

In `email_generator.py`, inside `EmailGenerator`, add (next to `_select_proof_point`):

```python
    def _select_proof_point_semantic(self, jd_data: dict,
                                     bundle) -> str:
        """Blend semantic similarity (icebreaker ↔ achievement) with JD-keyword score.

        On empty passage or embedding error, falls through to _select_proof_point.
        """
        passage = " ".join(p for p in (
            getattr(bundle, "best_signal_quote", "") or "",
            getattr(bundle, "current_focus", "") or "",
            getattr(bundle, "inferred_challenge", "") or "",
        ) if p).strip()

        if not passage:
            return self._select_proof_point(jd_data)

        try:
            ice_vec = self._embed_text(passage)
        except Exception as e:
            print(f"   [SemanticProof] embedding failed, falling back: {e}")
            return self._select_proof_point(jd_data)

        idx = self._get_ledger_index()
        sem_raw = {aid: max(0.0, _cosine_sim(ice_vec, vec))
                   for aid, vec in zip(idx.ids, idx.vectors)}
        sem_max = max(sem_raw.values(), default=0.0)
        sem_norm = {k: (v / sem_max if sem_max > 0 else 0.0)
                    for k, v in sem_raw.items()}

        jd_raw = self._jd_keyword_scores(jd_data)
        jd_max = max(jd_raw.values(), default=0)
        jd_norm = {k: (v / jd_max if jd_max > 0 else 0.0)
                   for k, v in jd_raw.items()}

        final = {aid: _ALPHA * sem_norm.get(aid, 0.0)
                      + _BETA * jd_norm.get(aid, 0.0)
                 for aid in idx.ids}
        if not final:
            return self._select_proof_point(jd_data)

        top_id = max(final, key=final.get)
        pos = idx.ids.index(top_id)
        ach = idx.achievements[pos]
        company = idx.companies[pos]

        # The sidecar does not store `action` explicitly — it stores `summary_text`.
        # Read `action` from the original ledger lookup for formatting, falling
        # back to summary_text if the original achievement isn't resolvable.
        # Look up by id in career_ledger.
        action = None
        for role_entry in self.career_ledger.get('work_experience', []):
            for a in role_entry.get('achievements', []):
                if a.get('id') == top_id:
                    action = a
                    break
            if action is not None:
                break
        if action is None:
            for proj in self.career_ledger.get('independent_projects', []):
                for a in proj.get('achievements', []):
                    if a.get('id') == top_id:
                        action = a
                        break
                if action is not None:
                    break
        if action is None:
            # Fixture or test case — use whatever the index entry carries.
            action = {"action": ach.get("action") or ach.get("summary_text", "")}

        return self._format_proof_line(action, company)
```

**Important:** the sidecar entry structure includes `summary_text` but *not* `action`. For the formatter we need `action` from the original ledger. The lookup by id above handles that. Test fixtures install ledger entries directly on `gen.career_ledger` (see Task 9 tests) OR stash an `action` key into the fixture index entries — both paths are covered by the fallback at the end.

- [ ] **Step 4: Run tests**

Run: `pytest tests/test_email_drafter.py -k semantic_selector -v`
Expected: all 4 PASS.

- [ ] **Step 5: Run full existing suite**

Run: `pytest tests/test_email_drafter.py -v`
Expected: all tests PASS.

- [ ] **Step 6: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): add _select_proof_point_semantic with blended scoring"
```

---

## Task 10: Wire the semantic selector into `_generate_email_two_layer`

**Files:**
- Modify: `email_generator.py` (around line 815)
- Test: `tests/test_email_drafter.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_email_drafter.py`:

```python
def test_generate_email_two_layer_uses_semantic_selector(monkeypatch):
    from email_generator import EmailGenerator
    gen = _make_generator()
    called = {"n": 0, "arg_bundle_quote": None}

    def fake_semantic(self, jd_data, bundle):
        called["n"] += 1
        called["arg_bundle_quote"] = bundle.best_signal_quote
        return "At FakeCo, I did fake work"

    monkeypatch.setattr(EmailGenerator, "_select_proof_point_semantic", fake_semantic)
    # Also stub Layer 1 summarize + Layer 2 composer + post-processing.
    from email_generator import RecipientInsightBundle
    stub_bundle = RecipientInsightBundle.model_validate({
        "best_signal": "post_quote",
        "best_signal_quote": "agent framework quote",
        "best_signal_source": "fixture",
        "current_focus": "", "inferred_challenge": "",
        "topical_overlap_keywords": [], "relevant_experience": [],
        "hiring_signal": None,
    })
    monkeypatch.setattr(gen, "summarize_recipient",
                        lambda *a, **kw: stub_bundle)
    monkeypatch.setattr(gen, "compose_email",
                        lambda **kw: __import__("email_generator").EmailDraft(
                            subject="s", icebreaker="i",
                            proof_line=kw.get("achievement_text") or "",
                            ask="a"))
    monkeypatch.setattr(gen, "_enforce_slot_lengths", lambda d: d)
    monkeypatch.setattr(gen, "_scan_banned_phrases", lambda d: d)
    monkeypatch.setattr(gen, "_render_email_from_slots",
                        lambda d, r: {"subject": d.subject, "body": d.proof_line})

    jd = {"role_title": "SE", "core_skills": [], "domain_keywords": [],
          "niche_tech_stack": []}
    recipient = {"persona": "hiring_manager"}
    out = gen._generate_email_two_layer("hiring_manager", jd, recipient, {})
    assert called["n"] == 1
    assert called["arg_bundle_quote"] == "agent framework quote"
    assert "FakeCo" in out["body"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_email_drafter.py::test_generate_email_two_layer_uses_semantic_selector -v`
Expected: FAIL — call site still uses `_select_proof_point`.

- [ ] **Step 3: Update the call site**

In `email_generator.py`, find (around line 815):

```python
        achievement = self._select_proof_point(jd_data, extra_keywords=list(bundle.topical_overlap_keywords))
```

Replace with:

```python
        achievement = self._select_proof_point_semantic(jd_data, bundle)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_email_drafter.py::test_generate_email_two_layer_uses_semantic_selector -v`
Expected: PASS.

- [ ] **Step 5: Run full suite**

Run: `pytest tests/test_email_drafter.py tests/test_build_ledger_index.py -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add email_generator.py tests/test_email_drafter.py
git commit -m "feat(email-drafter): wire semantic selector into two-layer orchestrator"
```

---

## Task 11: End-to-end smoke + README update

**Files:**
- Modify: `README.md` (or project equivalent if named differently)

- [ ] **Step 1: Run the real indexer to ensure sidecar is fresh**

Run: `python scripts/build_ledger_index.py` (no `--rebuild` — should skip if already current).
Expected: Either "up to date, skipping." or a rebuild message; sidecar exists.

- [ ] **Step 2: Manual semantic smoke**

Run:

```bash
python3 - <<'PY'
from email_generator import EmailGenerator, RecipientInsightBundle

gen = EmailGenerator()
bundle = RecipientInsightBundle.model_validate({
    "best_signal": "post_quote",
    "best_signal_quote": "we shipped an agent framework that lets customers spin up a dedicated agent per document type",
    "best_signal_source": "test",
    "current_focus": "scaling agentic extraction",
    "inferred_challenge": "reducing human doc review time",
    "topical_overlap_keywords": [],
    "relevant_experience": [],
    "hiring_signal": None,
})
jd = {"role_title": "Founding Engineer",
      "core_skills": ["Python", "FastAPI"],
      "domain_keywords": ["agents"],
      "niche_tech_stack": []}
out = gen._select_proof_point_semantic(jd, bundle)
print("PROOF:", out)
PY
```

Expected: output starts with `At ` and picks an agentic / LLM / document-extraction achievement — company should be one of `AutismGPT` (unlikely for agent framework), `eCloud Technology Co., Ltd.`, `NuOnc`, or `Independent` (for the networking or resume-tailoring projects). **Not** `Ant Group`, `China Construction Bank`, `Gedia Packaging`, `Boston College`.

If the selection looks wrong: do not blindly retune. First re-examine `compose_summary` output for that achievement (`python -c "import json; d=json.load(open('...')); print([a['summary_text'] for a in d['achievements'] if 'agent' in a['summary_text'].lower()])"`). The summary text drives the embedding.

- [ ] **Step 3: Full E2E smoke (optional, costs tokens)**

Run:

```bash
HM_ONLY=1 MAX_PER_PERSONA=10 MAX_TOTAL=10 python main.py
```

Eyeball the resulting 10 drafts in Gmail. Target: proof line shares vocabulary with icebreaker in ≥ 8/10.

- [ ] **Step 4: README note**

Append to `README.md` (or create a new `## Building the ledger index` section) — if `README.md` does not exist in the repo root, skip or create a stub file:

```markdown
## Ledger semantic index

The email drafter's proof-point selector uses a cached embedding index of
`career_ledger.yaml`. After editing the ledger, rebuild the index:

```
python scripts/build_ledger_index.py
```

This is safe to re-run; it is a no-op if the ledger hash hasn't changed.
Pass `--rebuild` to force re-embedding. Pass `--dry-run` to skip API calls
(writes zero-vector placeholders — useful for CI or testing wiring).

The index lives next to the ledger (path resolved from `CAREER_LEDGER_PATH` /
`CAREER_LEDGER_INDEX_PATH` env vars).
```

- [ ] **Step 5: Commit**

```bash
git add README.md
git commit -m "docs: note how to rebuild the ledger semantic index"
```

---

## Task 12: Regression — full suite and cleanup

- [ ] **Step 1: Run everything**

Run: `pytest tests/ -v`
Expected: all tests green.

- [ ] **Step 2: Check for orphaned code**

Confirm `bundle.topical_overlap_keywords` is no longer passed into `_select_proof_point` anywhere (it remains on the bundle for future use, but is no longer a proof-selection input). `grep` check:

Run:

```bash
grep -n "topical_overlap_keywords" email_generator.py
```

Expected: mentions are in the Layer 1 schema and `summarize_recipient` only — not in `_generate_email_two_layer`.

- [ ] **Step 3: Final commit (if any cleanup needed)**

If no code changes are required, skip. Otherwise:

```bash
git add -u
git commit -m "chore(email-drafter): cleanup after semantic selector wiring"
```

---

## Notes for the implementer

- **Why pure Python math, not numpy:** numpy is not in `requirements.txt` and the vector math here is trivially small (40×1536 per email, <1ms). Adding a dep for this is unjustified.
- **Why the sidecar stores both the ledger hash and the embedding model:** either field changing invalidates the index. Silent acceptance of a stale index with the wrong model produces garbage rankings; the loud error is intentional.
- **Why `_select_proof_point` is preserved:** it remains the fallback path for empty-passage and embed-failure cases in the two-layer route, AND is still the primary selector for the legacy single-layer personas. Do not delete it.
- **On the `action` lookup in Task 9:** the sidecar stores `summary_text` but `_format_proof_line` needs the original `action`. We look it up by id from `self.career_ledger`. If the id is missing (fixtures, tests), we fall back to the index entry's own `action` field. Both paths are covered by tests.
- **If you find the proof lines still feel off after all tests pass:** do not tune `_ALPHA`/`_BETA` until you have eyeballed at least 10 real drafts and identified a consistent failure mode. Reflex tuning on one bad example wastes iteration.
