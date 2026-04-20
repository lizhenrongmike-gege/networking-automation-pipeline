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

# Import shared constants from email_generator so there's one source of truth.
_sys = sys
_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from email_generator import (
    _EMBEDDING_MODEL,
    _EMBEDDING_DIM,
    _INDEX_SCHEMA_VERSION as _SCHEMA,
)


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
    ledger_hash = sha256_of_file(ledger_path)
    if not rebuild and os.path.exists(index_path):
        try:
            with open(index_path, "r", encoding="utf-8") as _f:
                existing = json.load(_f)
            if existing.get("ledger_sha256") == ledger_hash \
                    and existing.get("schema_version") == _SCHEMA \
                    and existing.get("embedding_model") == _EMBEDDING_MODEL:
                print("up to date, skipping.")
                return existing
        except Exception as e:
            print(f"existing sidecar unreadable, rebuilding: {e}")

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
