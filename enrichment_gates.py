"""Post-enrichment validation gates. Pure functions — no I/O, unit-testable.

Gates return a dict: {"passed": bool, "reason": str, ...extra_fields}.
Callers decide how to act on the result.
"""
from typing import Dict, Optional

from main import _company_matches  # existing fuzzy matcher


def _normalize_slug(slug: Optional[str]) -> str:
    if not slug:
        return ""
    s = slug.strip().lower().rstrip("/").rstrip("-")
    if s.startswith("the-"):
        s = s[4:]
    return s


def gate_company_match(
    contact: Dict,
    target_company: str,
    target_slug: str,
    company_url: str = "",
) -> Dict:
    """Verify the contact actually works at the target company.

    Ordered checks (first match wins):
      1. Exact slug match on current company.
      2. Fuzzy name match via existing _company_matches (fallback when slug missing).
      3. Concurrent experience entry with matching slug (end_date null/empty).
    """
    tgt = _normalize_slug(target_slug)
    cur_slug = _normalize_slug(contact.get("current_company_slug"))
    cur_company = contact.get("current_company") or ""

    if tgt and cur_slug and tgt == cur_slug:
        return {"passed": True, "reason": "slug_exact"}

    if (not tgt or not cur_slug) and cur_company:
        if _company_matches(cur_company, target_company, company_url):
            return {"passed": True, "reason": "fuzzy"}

    for entry in contact.get("experience") or []:
        end = entry.get("end_date") or ""
        if end:
            continue
        entry_slug = _normalize_slug(entry.get("company_slug"))
        if tgt and entry_slug and tgt == entry_slug:
            return {
                "passed": True,
                "reason": "concurrent",
                "enriched_company": entry.get("company") or "",
                "enriched_title": entry.get("title") or "",
            }

    return {"passed": False, "reason": f"company_mismatch:{cur_company}"}
