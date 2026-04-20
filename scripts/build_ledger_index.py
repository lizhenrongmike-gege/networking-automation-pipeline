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
