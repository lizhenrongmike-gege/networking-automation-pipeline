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


import re

_HM_PATTERN = re.compile(
    r"\b(senior director|senior manager|vice president|vp|co-founder|"
    r"head|director|manager|lead|chief|founder|owner|principal|president)\b",
    re.IGNORECASE,
)

_SIGNAL_ALIASES = {
    "vp": "vice president/vp",
    "vice president": "vice president/vp",
}


def gate_bc_alumni(contact: Dict) -> Dict:
    """True when any education entry matches Boston College (not the high school)."""
    for e in contact.get("education") or []:
        name = (e.get("schoolName") or e.get("title") or "").lower()
        if "boston college high school" in name:
            continue
        if "boston college" in name:
            return {"passed": True, "reason": "bc_match"}
    return {"passed": False, "reason": "no_bc_education"}


def gate_hm_seniority(contact: Dict) -> Dict:
    """Verify a hiring_manager persona actually has seniority signals.

    Checks headline and about only — experience titles are not used because
    individual-contributor roles can have senior-sounding titles.
    On fail, returns demote_to='senior_ic' rather than dropping — the contact
    is still useful, just at a different outreach tier.
    """
    haystack = " ".join([
        contact.get("headline") or "",
        contact.get("about") or "",
    ]).lower()
    matches = _HM_PATTERN.findall(haystack)
    signals = sorted({_SIGNAL_ALIASES.get(m.lower(), m.lower()) for m in matches})
    if signals:
        return {"passed": True, "signals": signals}
    return {"passed": False, "demote_to": "senior_ic", "signals": []}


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
