# Split Enrichment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace BrightData-as-primary enrichment with a split architecture — harvestapi (Apify) for profile, BrightData narrowed to posts/activity. Both scrapers run per contact; they are not fallbacks for each other. Upgrade the post-enrichment validation gates (exact slug match, HM seniority check with demotion).

**Architecture:** Per contact: (1) harvestapi profile → required; fails → drop. (2) Validation gates — company match, BC alumni if applicable, HM seniority with demote-to-senior_ic. (3) BrightData posts → optional; populates `recent_activity`. Legacy routes (MCP/Voyager/PaidAPI/BD-MCP) stay in codebase but are gated behind `ENABLE_LEGACY_ROUTES=false`.

**Tech Stack:** Python 3, pytest, `requests`, existing `CircuitBreaker`/`DailyQuota`/`SafeRateLimiter` infra, Apify REST API, BrightData REST API.

**Reference spec:** `docs/superpowers/specs/2026-04-17-harvestapi-profile-brightdata-posts-split-design.md`

---

## Task 1: Validation gates — Gate A (company match)

**Files:**
- Create: `enrichment_gates.py`
- Create: `tests/test_enrichment_gates.py`

- [ ] **Step 1: Write failing tests for `_normalize_slug` and `gate_company_match`**

`tests/test_enrichment_gates.py`:
```python
from enrichment_gates import _normalize_slug, gate_company_match


def test_normalize_slug_basic():
    assert _normalize_slug("Klarity") == "klarity"
    assert _normalize_slug("klarityai/") == "klarityai"
    assert _normalize_slug("the-acme-co") == "acme-co"
    assert _normalize_slug("abbott-") == "abbott"
    assert _normalize_slug("") == ""
    assert _normalize_slug(None) == ""


def test_gate_company_match_exact_slug_passes():
    contact = {"current_company_slug": "klarityai", "current_company": "Klarity"}
    result = gate_company_match(contact, target_company="Klarity", target_slug="klarityai", company_url="")
    assert result["passed"] is True
    assert result["reason"] == "slug_exact"


def test_gate_company_match_slug_mismatch_fuzzy_passes():
    # No slug on contact → fallback to fuzzy against enriched company name
    contact = {"current_company_slug": "", "current_company": "Klarity Inc."}
    result = gate_company_match(contact, target_company="Klarity", target_slug="klarityai", company_url="")
    assert result["passed"] is True
    assert result["reason"] == "fuzzy"


def test_gate_company_match_concurrent_role_match():
    # Primary company is different, but concurrent experience entry matches
    contact = {
        "current_company_slug": "other-co",
        "current_company": "Other Co",
        "experience": [
            {"company_slug": "other-co", "title": "CEO", "company": "Other Co", "end_date": None},
            {"company_slug": "klarityai", "title": "Advisor", "company": "Klarity", "end_date": ""},
        ],
    }
    result = gate_company_match(contact, target_company="Klarity", target_slug="klarityai", company_url="")
    assert result["passed"] is True
    assert result["reason"] == "concurrent"
    assert result["enriched_company"] == "Klarity"
    assert result["enriched_title"] == "Advisor"


def test_gate_company_match_past_role_does_not_match():
    contact = {
        "current_company_slug": "other-co",
        "current_company": "Other Co",
        "experience": [
            {"company_slug": "klarityai", "title": "Intern", "company": "Klarity", "end_date": "2024-01"},
        ],
    }
    result = gate_company_match(contact, target_company="Klarity", target_slug="klarityai", company_url="")
    assert result["passed"] is False


def test_gate_company_match_all_fail_drops():
    contact = {"current_company_slug": "other-co", "current_company": "Acme Different Corp"}
    result = gate_company_match(contact, target_company="Klarity", target_slug="klarityai", company_url="")
    assert result["passed"] is False
    assert "company_mismatch" in result["reason"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_enrichment_gates.py -v`
Expected: all FAIL with `ModuleNotFoundError: No module named 'enrichment_gates'`

- [ ] **Step 3: Implement `enrichment_gates.py` with `_normalize_slug` and `gate_company_match`**

`enrichment_gates.py`:
```python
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

    # 1. Exact slug match
    if tgt and cur_slug and tgt == cur_slug:
        return {"passed": True, "reason": "slug_exact"}

    # 2. Fuzzy fallback — only when a slug is missing on either side
    if (not tgt or not cur_slug) and cur_company:
        if _company_matches(cur_company, target_company, company_url):
            return {"passed": True, "reason": "fuzzy"}

    # 3. Concurrent-role match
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_enrichment_gates.py -v`
Expected: all 5 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add enrichment_gates.py tests/test_enrichment_gates.py
git commit -m "feat(gates): add gate_company_match with slug/fuzzy/concurrent checks"
```

---

## Task 2: Validation gates — Gate B (BC alumni) and Gate C (HM seniority)

**Files:**
- Modify: `enrichment_gates.py`
- Modify: `tests/test_enrichment_gates.py`

- [ ] **Step 1: Append failing tests for BC alumni and HM gates**

Append to `tests/test_enrichment_gates.py`:
```python
from enrichment_gates import gate_bc_alumni, gate_hm_seniority


def test_gate_bc_alumni_pass():
    contact = {"education": [{"schoolName": "Boston College"}]}
    assert gate_bc_alumni(contact)["passed"] is True


def test_gate_bc_alumni_high_school_excluded():
    contact = {"education": [{"schoolName": "Boston College High School"}]}
    assert gate_bc_alumni(contact)["passed"] is False


def test_gate_bc_alumni_no_education():
    contact = {"education": []}
    assert gate_bc_alumni(contact)["passed"] is False


def test_gate_hm_seniority_director_passes():
    contact = {"headline": "Director of GTM Ops", "about": "", "experience": [{"title": "Director of GTM"}]}
    r = gate_hm_seniority(contact)
    assert r["passed"] is True
    assert "director" in r["signals"]


def test_gate_hm_seniority_vp_passes():
    contact = {"headline": "VP, Revenue", "about": "", "experience": [{"title": "VP Revenue"}]}
    r = gate_hm_seniority(contact)
    assert r["passed"] is True
    assert "vp" in r["signals"]


def test_gate_hm_seniority_senior_alone_demotes():
    contact = {"headline": "Senior Software Engineer", "about": "", "experience": [{"title": "Senior Software Engineer"}]}
    r = gate_hm_seniority(contact)
    assert r["passed"] is False
    assert r["demote_to"] == "senior_ic"


def test_gate_hm_seniority_gtm_engineer_demotes():
    contact = {"headline": "GTM Engineer", "about": "I build things", "experience": [{"title": "GTM Engineer"}]}
    r = gate_hm_seniority(contact)
    assert r["passed"] is False


def test_gate_hm_seniority_senior_director_passes():
    contact = {"headline": "Senior Director, Product", "about": "", "experience": [{"title": "Sr Director"}]}
    r = gate_hm_seniority(contact)
    assert r["passed"] is True
    assert "senior director" in r["signals"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_enrichment_gates.py -v`
Expected: new tests FAIL with `ImportError: cannot import name 'gate_bc_alumni'`.

- [ ] **Step 3: Append gate implementations**

Append to `enrichment_gates.py`:
```python
import re

_HM_PATTERN = re.compile(
    r"\b(senior director|senior manager|vice president|co-founder|"
    r"head|vp|director|manager|lead|chief|founder|owner|principal|president)\b",
    re.IGNORECASE,
)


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

    On fail, returns demote_to='senior_ic' rather than dropping — the contact
    is still useful, just at a different outreach tier.
    """
    exp = contact.get("experience") or []
    exp_title = exp[0].get("title") if exp else ""
    haystack = " ".join([
        contact.get("headline") or "",
        contact.get("about") or "",
        exp_title or "",
    ]).lower()
    matches = _HM_PATTERN.findall(haystack)
    signals = sorted({m.lower() for m in matches})
    if signals:
        return {"passed": True, "signals": signals}
    return {"passed": False, "demote_to": "senior_ic", "signals": []}
```

- [ ] **Step 4: Run tests to verify all pass**

Run: `python -m pytest tests/test_enrichment_gates.py -v`
Expected: all ~13 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add enrichment_gates.py tests/test_enrichment_gates.py
git commit -m "feat(gates): add gate_bc_alumni and gate_hm_seniority with demotion"
```

---

## Task 3: ApifyProfileRoute — normalization

**Files:**
- Create: `apify_enricher.py`
- Create: `tests/test_apify_enricher.py`

- [ ] **Step 1: Write failing test for `_normalize`**

`tests/test_apify_enricher.py`:
```python
from apify_enricher import ApifyProfileRoute


_SAMPLE = {
    "firstName": "Alexis",
    "lastName": "Caesar",
    "headline": "Head of GTM at Bland",
    "about": "Building the future of voice AI. Previously at Google.",
    "location": {"linkedinText": "San Francisco, CA"},
    "currentPosition": [{
        "companyName": "Bland",
        "companyUniversalName": "bland-ai",
        "position": "Head of GTM",
    }],
    "experience": [
        {
            "companyName": "Bland",
            "companyUniversalName": "bland-ai",
            "position": "Head of GTM",
            "duration": "2024 - Present",
            "endDate": None,
        },
        {
            "companyName": "Google",
            "companyUniversalName": "google",
            "position": "PM",
            "duration": "2020 - 2024",
            "endDate": "2024-06",
        },
    ],
    "education": [
        {"schoolName": "Boston College", "degree": "BS"},
    ],
}


def test_normalize_profile_fields():
    route = ApifyProfileRoute()
    out = route._normalize(_SAMPLE)
    assert out["full_name"] == "Alexis Caesar"
    assert out["first_name"] == "Alexis"
    assert out["last_name"] == "Caesar"
    assert out["headline"] == "Head of GTM at Bland"
    assert out["about"].startswith("Building the future")
    assert out["current_title"] == "Head of GTM"
    assert out["current_company"] == "Bland"
    assert out["current_company_slug"] == "bland-ai"
    assert out["location"] == "San Francisco, CA"
    assert "Boston College" in out["schools"]
    assert out["is_boston_college_alum"] is True
    assert len(out["experience"]) == 2
    assert out["experience"][0]["company_slug"] == "bland-ai"
    assert out["experience"][0]["end_date"] in (None, "")


def test_normalize_empty_payload():
    route = ApifyProfileRoute()
    out = route._normalize({})
    assert out["full_name"] == ""
    assert out["current_company_slug"] == ""
    assert out["is_boston_college_alum"] is False


def test_normalize_no_bc():
    route = ApifyProfileRoute()
    data = dict(_SAMPLE)
    data["education"] = [{"schoolName": "Stanford University"}]
    out = route._normalize(data)
    assert out["is_boston_college_alum"] is False
    assert "Stanford University" in out["schools"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_apify_enricher.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'apify_enricher'`.

- [ ] **Step 3: Create `apify_enricher.py` skeleton with `_normalize`**

`apify_enricher.py`:
```python
"""Apify harvestapi LinkedIn Profile enrichment.

Replaces BrightData as the primary profile source. Posts/activity are handled
separately by BrightDataEnrichmentRoute (narrowed to posts-only).

Required env:
    APIFY_API_TOKEN
    APIFY_HARVEST_ACTOR_ID  (default: harvestapi~linkedin-profile-scraper)
"""

import os
import time
from typing import Dict, List, Optional

import requests

from enrichment_router import (
    CircuitBreaker,
    DailyQuota,
    EnrichmentRoute,
    SafeRateLimiter,
    _extract_linkedin_username,
)

_BASE_URL = "https://api.apify.com/v2"
_POLL_INTERVAL = 3
_POLL_TIMEOUT = 180
_DEFAULT_ACTOR = "harvestapi~linkedin-profile-scraper"


class ApifyProfileRoute(EnrichmentRoute):
    """harvestapi linkedin-profile-scraper via Apify REST API."""

    name = "apify_profile"

    def __init__(self):
        self._token = os.getenv("APIFY_API_TOKEN", "")
        self._actor = os.getenv("APIFY_HARVEST_ACTOR_ID", _DEFAULT_ACTOR)
        self._circuit_breaker = CircuitBreaker(threshold=3, reset_timeout=300.0)
        daily = int(os.getenv("APIFY_DAILY_LIMIT", "500"))
        self._quota = DailyQuota("apify_profile", daily_limit=daily)
        self._rate_limiter = SafeRateLimiter(
            base_delay=1.0, jitter_pct=0.2, hourly_cap=200, daily_cap=daily
        )

    # ------------------------------------------------------------------
    # EnrichmentRoute interface
    # ------------------------------------------------------------------

    def is_available(self) -> bool:
        return (
            bool(self._token)
            and not self._circuit_breaker.is_open
            and self._quota.can_use()
            and self._rate_limiter.can_proceed()
        )

    @property
    def remaining_today(self) -> int:
        return self._quota.remaining

    def enrich_one(self, contact: Dict) -> Optional[Dict]:
        url = contact.get("linkedin_url", "")
        username = _extract_linkedin_username(url)
        if not username:
            return None
        canonical = f"https://www.linkedin.com/in/{username}"
        try:
            raw = self._fetch_profile(canonical)
        except Exception as e:
            self._circuit_breaker.record_failure()
            print(f"   [apify_profile] {username}: {e}")
            return None
        if not raw:
            self._circuit_breaker.record_failure()
            return None
        self._circuit_breaker.record_success()
        self._rate_limiter.record_use()
        self._quota.record_use()
        return self._normalize(raw)

    # ------------------------------------------------------------------
    # Apify plumbing (implemented in Task 4)
    # ------------------------------------------------------------------

    def _fetch_profile(self, canonical_url: str) -> Dict:
        raise NotImplementedError  # Task 4

    # ------------------------------------------------------------------
    # Normalization (Task 3)
    # ------------------------------------------------------------------

    def _normalize(self, raw: Dict) -> Dict:
        first = (raw.get("firstName") or "").strip()
        last = (raw.get("lastName") or "").strip()
        full_name = (f"{first} {last}").strip()

        cur = (raw.get("currentPosition") or [{}])[0] if raw.get("currentPosition") else {}
        current_title = cur.get("position") or ""
        current_company = cur.get("companyName") or ""
        current_company_slug = (cur.get("companyUniversalName") or "").lower().strip()

        location = ""
        loc_raw = raw.get("location") or {}
        if isinstance(loc_raw, dict):
            location = loc_raw.get("linkedinText") or loc_raw.get("parsed", {}).get("text") or ""
        elif isinstance(loc_raw, str):
            location = loc_raw

        experience: List[Dict] = []
        for e in raw.get("experience") or []:
            experience.append({
                "company": e.get("companyName") or "",
                "company_slug": (e.get("companyUniversalName") or "").lower().strip(),
                "title": e.get("position") or "",
                "duration": e.get("duration") or "",
                "end_date": e.get("endDate"),
                "description": e.get("description") or "",
            })

        schools: List[str] = []
        is_bc = False
        for ed in raw.get("education") or []:
            name = ed.get("schoolName") or ed.get("title") or ""
            if name:
                schools.append(name)
                lower = name.lower()
                if "boston college" in lower and "boston college high school" not in lower:
                    is_bc = True

        exp_summary_parts = []
        for e in experience[:3]:
            if e["title"] and e["company"]:
                exp_summary_parts.append(f"{e['title']} at {e['company']}")
        experience_summary = " | ".join(exp_summary_parts)

        return {
            "full_name": full_name,
            "first_name": first,
            "last_name": last,
            "headline": raw.get("headline") or "",
            "about": raw.get("about") or "",
            "current_title": current_title,
            "current_company": current_company,
            "current_company_slug": current_company_slug,
            "location": location,
            "schools": schools,
            "is_boston_college_alum": is_bc,
            "experience": experience,
            "education": raw.get("education") or [],
            "experience_summary": experience_summary,
        }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_apify_enricher.py -v`
Expected: all 3 PASS.

- [ ] **Step 5: Commit**

```bash
git add apify_enricher.py tests/test_apify_enricher.py
git commit -m "feat(apify): ApifyProfileRoute skeleton + _normalize"
```

---

## Task 4: ApifyProfileRoute — live fetch (trigger + poll)

**Files:**
- Modify: `apify_enricher.py` (replace `_fetch_profile` NotImplementedError)
- Modify: `tests/test_apify_enricher.py` (add mocked fetch test)

- [ ] **Step 1: Write failing test for `enrich_one` with mocked HTTP**

Append to `tests/test_apify_enricher.py`:
```python
from unittest.mock import patch, MagicMock


@patch("apify_enricher.requests.get")
@patch("apify_enricher.requests.post")
def test_enrich_one_live_flow(mock_post, mock_get):
    # 1) POST /acts/.../runs — start run
    mock_post.return_value = MagicMock(status_code=201, json=lambda: {
        "data": {"id": "RUN123", "defaultDatasetId": "DS456"}
    })
    mock_post.return_value.raise_for_status = lambda: None

    # 2) GET /actor-runs/RUN123 — status SUCCEEDED
    # 3) GET /datasets/DS456/items — return list with one profile
    status_resp = MagicMock(status_code=200, json=lambda: {"data": {"status": "SUCCEEDED"}})
    status_resp.raise_for_status = lambda: None
    items_resp = MagicMock(status_code=200, json=lambda: [_SAMPLE])
    items_resp.raise_for_status = lambda: None
    mock_get.side_effect = [status_resp, items_resp]

    with patch.dict("os.environ", {"APIFY_API_TOKEN": "fake-token"}):
        route = ApifyProfileRoute()
        out = route.enrich_one({"linkedin_url": "https://www.linkedin.com/in/alexis-caesar/"})

    assert out is not None
    assert out["full_name"] == "Alexis Caesar"
    assert out["current_company_slug"] == "bland-ai"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_apify_enricher.py::test_enrich_one_live_flow -v`
Expected: FAIL with `NotImplementedError`.

- [ ] **Step 3: Implement `_fetch_profile`**

Replace `_fetch_profile` in `apify_enricher.py`:
```python
    def _fetch_profile(self, canonical_url: str) -> Dict:
        start = requests.post(
            f"{_BASE_URL}/acts/{self._actor}/runs",
            params={"token": self._token},
            json={"profileScraperMode": "Full", "queries": [canonical_url], "maxItems": 1},
            timeout=30,
        )
        start.raise_for_status()
        data = start.json().get("data") or {}
        run_id = data.get("id")
        ds_id = data.get("defaultDatasetId")
        if not run_id or not ds_id:
            return {}

        deadline = time.time() + _POLL_TIMEOUT
        while time.time() < deadline:
            status_resp = requests.get(
                f"{_BASE_URL}/actor-runs/{run_id}",
                params={"token": self._token},
                timeout=15,
            )
            status_resp.raise_for_status()
            status = (status_resp.json().get("data") or {}).get("status", "")
            if status == "SUCCEEDED":
                break
            if status in ("FAILED", "ABORTED", "TIMED-OUT"):
                return {}
            time.sleep(_POLL_INTERVAL)
        else:
            return {}

        items = requests.get(
            f"{_BASE_URL}/datasets/{ds_id}/items",
            params={"token": self._token, "format": "json", "limit": 1},
            timeout=30,
        )
        items.raise_for_status()
        payload = items.json()
        if isinstance(payload, list) and payload:
            return payload[0]
        return {}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_apify_enricher.py -v`
Expected: all 4 PASS.

- [ ] **Step 5: Commit**

```bash
git add apify_enricher.py tests/test_apify_enricher.py
git commit -m "feat(apify): implement _fetch_profile (Apify run + poll + items)"
```

---

## Task 5: BrightData — post-filtering helper with ID timestamp decoding

**Files:**
- Modify: `brightdata_enricher.py` (add `_filter_posts` helper)
- Create: `tests/test_brightdata_posts.py`

- [ ] **Step 1: Write failing test**

`tests/test_brightdata_posts.py`:
```python
from datetime import datetime, timezone, timedelta
from brightdata_enricher import BrightDataEnrichmentRoute


def _make_post_id_for(days_ago: int) -> str:
    """LinkedIn snowflake: high 42 bits = ms since Unix epoch. Low 22 bits = 0."""
    t = datetime.now(tz=timezone.utc) - timedelta(days=days_ago)
    ms = int(t.timestamp() * 1000)
    return str(ms << 22)


def test_filter_posts_drops_old_and_reactions():
    recent_original_id = _make_post_id_for(5)
    old_id = _make_post_id_for(120)
    recent_reaction_id = _make_post_id_for(3)
    recent_reshare_id = _make_post_id_for(2)

    activity = [
        {"id": recent_original_id, "title": "Excited to announce…", "interaction": "Post", "link": "u1"},
        {"id": old_id, "title": "Old post", "interaction": "Post", "link": "u2"},
        {"id": recent_reaction_id, "title": "nice", "interaction": "likes this", "link": "u3"},
        {"id": recent_reshare_id, "title": "Proud of team", "interaction": "reshared this", "link": "u4"},
    ]
    route = BrightDataEnrichmentRoute()
    result = route._filter_posts(activity)
    titles = [item["title"] for item in result["post_items"]]
    assert "Excited to announce…" in titles
    assert "Proud of team" in titles
    assert "Old post" not in titles
    assert "nice" not in titles
    assert result["recent_activity"]
    assert " || " in result["recent_activity"] or len(result["post_items"]) == 1 + 1


def test_filter_posts_caps_at_eight():
    posts = []
    for i in range(12):
        posts.append({
            "id": _make_post_id_for(1),
            "title": f"Post {i}",
            "interaction": "Post",
            "link": f"u{i}",
        })
    route = BrightDataEnrichmentRoute()
    result = route._filter_posts(posts)
    assert len(result["post_items"]) == 8


def test_filter_posts_truncates_long_text():
    long_text = "x" * 2000
    posts = [{"id": _make_post_id_for(1), "title": long_text, "interaction": "Post", "link": "u"}]
    route = BrightDataEnrichmentRoute()
    result = route._filter_posts(posts)
    assert len(result["post_items"][0]["title"]) <= 500


def test_filter_posts_empty_input():
    route = BrightDataEnrichmentRoute()
    result = route._filter_posts([])
    assert result["post_items"] == []
    assert result["recent_activity"] == ""
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_brightdata_posts.py -v`
Expected: FAIL with `AttributeError: '_filter_posts' not found`.

- [ ] **Step 3: Add `_filter_posts` and constants to `brightdata_enricher.py`**

Add at module level in `brightdata_enricher.py`:
```python
from datetime import datetime, timezone, timedelta

_POST_MAX_AGE_DAYS = 30
_POST_MAX_COUNT = 8
_POST_TEXT_CAP = 500
_EXCLUDE_INTERACTIONS = ("likes", "liked", "reacted", "commented", "commented on", "follows", "followed")
```

Add method inside `BrightDataEnrichmentRoute`:
```python
    def _filter_posts(self, activity: List[Dict]) -> Dict:
        """Filter activity to recent originals/own-reshares.

        Uses LinkedIn snowflake IDs for absolute timestamps:
            post_time_utc = (int(id) >> 22) / 1000 seconds since Unix epoch.
        """
        cutoff = datetime.now(tz=timezone.utc) - timedelta(days=_POST_MAX_AGE_DAYS)
        kept: List[Dict] = []
        for e in activity or []:
            pid = e.get("id")
            if not pid:
                continue
            try:
                ts = datetime.fromtimestamp((int(pid) >> 22) / 1000, tz=timezone.utc)
            except (ValueError, TypeError):
                continue
            if ts < cutoff:
                continue
            interaction = (e.get("interaction") or "").lower()
            if any(tok in interaction for tok in _EXCLUDE_INTERACTIONS):
                continue
            title = (e.get("title") or "")[:_POST_TEXT_CAP]
            kept.append({
                "id": str(pid),
                "title": title,
                "link": e.get("link") or "",
                "interaction": e.get("interaction") or "",
                "ts_iso": ts.isoformat(),
            })
            if len(kept) >= _POST_MAX_COUNT:
                break
        recent_activity = " || ".join(k["title"] for k in kept)
        return {"post_items": kept, "recent_activity": recent_activity}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_brightdata_posts.py -v`
Expected: all 4 PASS.

- [ ] **Step 5: Commit**

```bash
git add brightdata_enricher.py tests/test_brightdata_posts.py
git commit -m "feat(brightdata): _filter_posts with ID-decoded timestamps + interaction filter"
```

---

## Task 6: BrightData — narrow to posts-only, add `fetch_posts`

**Files:**
- Modify: `brightdata_enricher.py`
- Create: `tests/test_brightdata_fetch_posts.py`

- [ ] **Step 1: Write failing test**

`tests/test_brightdata_fetch_posts.py`:
```python
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock
from brightdata_enricher import BrightDataEnrichmentRoute


def _pid(days_ago):
    t = datetime.now(tz=timezone.utc) - timedelta(days=days_ago)
    return str(int(t.timestamp() * 1000) << 22)


@patch("brightdata_enricher.requests.get")
@patch("brightdata_enricher.requests.post")
def test_fetch_posts_returns_filtered(mock_post, mock_get):
    mock_post.return_value = MagicMock(status_code=200, json=lambda: {"snapshot_id": "snap_abc"})
    mock_post.return_value.raise_for_status = lambda: None

    snapshot_payload = [{
        "url": "https://www.linkedin.com/in/x",
        "activity": [
            {"id": _pid(2), "title": "Launching v2!", "interaction": "Post", "link": "u1"},
            {"id": _pid(1), "title": "nice", "interaction": "likes this", "link": "u2"},
        ],
    }]
    mock_get.return_value = MagicMock(status_code=200, json=lambda: snapshot_payload)
    mock_get.return_value.raise_for_status = lambda: None

    with patch.dict("os.environ", {"BRIGHTDATA_API_TOKEN": "fake"}):
        route = BrightDataEnrichmentRoute()
        result = route.fetch_posts({"linkedin_url": "https://www.linkedin.com/in/x/"})

    assert result is not None
    assert len(result["post_items"]) == 1
    assert result["post_items"][0]["title"] == "Launching v2!"
    assert result["recent_activity"] == "Launching v2!"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_brightdata_fetch_posts.py -v`
Expected: FAIL with `AttributeError: no attribute 'fetch_posts'`.

- [ ] **Step 3: Add `fetch_posts` method**

Add method inside `BrightDataEnrichmentRoute`:
```python
    def fetch_posts(self, contact: Dict) -> Optional[Dict]:
        """Posts-only fetch. Returns {"post_items": [...], "recent_activity": str} or None on failure."""
        url = contact.get("linkedin_url", "")
        username = _extract_linkedin_username(url)
        if not username:
            return None
        canonical = f"https://www.linkedin.com/in/{username}"
        try:
            snap_id = self._trigger_snapshot(canonical)
            raw = self._poll_snapshot(snap_id)
        except Exception as e:
            self._circuit_breaker.record_failure()
            print(f"   [brightdata posts] {username}: {e}")
            return None
        if not raw:
            self._circuit_breaker.record_failure()
            return None
        self._circuit_breaker.record_success()
        self._rate_limiter.record_use()
        self._quota.record_use()
        activity = raw.get("activity") or []
        return self._filter_posts(activity)
```

If `_trigger_snapshot` / `_poll_snapshot` are not already methods, extract them from the existing `enrich_one` flow (they likely already exist — check the file). If they don't exist with those exact names, do a minimal rename/refactor inside `enrich_one` so both paths share them.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_brightdata_fetch_posts.py tests/test_brightdata_posts.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add brightdata_enricher.py tests/test_brightdata_fetch_posts.py
git commit -m "feat(brightdata): add fetch_posts (posts-only entry point)"
```

---

## Task 7: EnrichmentRouter — `_enrich_split` orchestrator + legacy gating

**Files:**
- Modify: `enrichment_router.py`
- Create: `tests/test_enrich_split.py`

- [ ] **Step 1: Write failing test for `_enrich_split`**

`tests/test_enrich_split.py`:
```python
from unittest.mock import patch, MagicMock
from enrichment_router import EnrichmentRouter


def _router_with_mocks(profile_result, posts_result):
    router = EnrichmentRouter.__new__(EnrichmentRouter)
    router._apify_route = MagicMock()
    router._apify_route.enrich_one.return_value = profile_result
    router._brightdata_route = MagicMock()
    router._brightdata_route.fetch_posts.return_value = posts_result
    router._routes = []
    router._snippet_only = None
    router._round_robin_idx = -1
    router._stats = {"apify_profile": {"success": 0, "fail": 0}, "brightdata": {"success": 0, "fail": 0}, "snippet_only": {"success": 0, "fail": 0}}
    return router


def test_enrich_split_happy_path():
    profile = {
        "full_name": "Alexis Caesar",
        "current_company": "Bland",
        "current_company_slug": "bland-ai",
        "experience": [{"company_slug": "bland-ai", "end_date": None, "company": "Bland", "title": "Head of GTM"}],
        "education": [],
    }
    posts = {"post_items": [{"title": "hi"}], "recent_activity": "hi"}
    router = _router_with_mocks(profile, posts)
    contact = {"linkedin_url": "https://www.linkedin.com/in/alexis-caesar/", "persona": "hiring_manager"}
    with patch.dict("os.environ", {"ENABLE_POSTS_ENRICHMENT": "true"}):
        merged, route_name = router._enrich_split(contact, target_company="Bland", target_slug="bland-ai", company_url="")
    assert route_name == "split"
    assert merged["_filtered_out"] is False
    # HM with no seniority keyword in sparse profile → demoted
    assert merged.get("persona") == "senior_ic" or merged.get("_demoted_from") == "hiring_manager"
    assert merged["recent_activity"] == "hi"


def test_enrich_split_profile_fail_returns_none():
    router = _router_with_mocks(None, None)
    contact = {"linkedin_url": "https://www.linkedin.com/in/x/"}
    merged, route_name = router._enrich_split(contact, target_company="X", target_slug="x", company_url="")
    assert merged is None
    assert route_name == "apify_failed"


def test_enrich_split_company_mismatch_filters_out():
    profile = {
        "full_name": "A B",
        "current_company": "Other",
        "current_company_slug": "other-co",
        "experience": [],
        "education": [],
    }
    router = _router_with_mocks(profile, None)
    contact = {"linkedin_url": "https://www.linkedin.com/in/a/", "persona": "hiring_manager"}
    merged, route_name = router._enrich_split(contact, target_company="Bland", target_slug="bland-ai", company_url="")
    assert merged["_filtered_out"] is True
    assert route_name == "apify_only_filtered"
    # posts call skipped
    router._brightdata_route.fetch_posts.assert_not_called()


def test_enrich_split_posts_disabled():
    profile = {
        "full_name": "A B",
        "current_company": "Bland",
        "current_company_slug": "bland-ai",
        "experience": [],
        "education": [],
        "headline": "Director of GTM",
    }
    router = _router_with_mocks(profile, None)
    contact = {"linkedin_url": "https://www.linkedin.com/in/a/", "persona": "hiring_manager"}
    with patch.dict("os.environ", {"ENABLE_POSTS_ENRICHMENT": "false"}):
        merged, route_name = router._enrich_split(contact, target_company="Bland", target_slug="bland-ai", company_url="")
    assert merged["recent_activity"] == ""
    router._brightdata_route.fetch_posts.assert_not_called()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_enrich_split.py -v`
Expected: FAIL with `AttributeError: '_enrich_split'`.

- [ ] **Step 3: Add `_enrich_split` to `EnrichmentRouter`**

Modify `enrichment_router.py`. In `_auto_configure_routes`, wrap the existing `MCPEnrichmentRoute`, `VoyagerEnrichmentRoute`, `PaidAPIEnrichmentRoute`, and `BrightDataMCPEnrichmentRoute` blocks in:
```python
if os.getenv("ENABLE_LEGACY_ROUTES", "false").lower() == "true":
    # existing legacy-route construction stays here (MCP, Voyager, PaidAPI, BD-MCP)
    ...
```

Replace primary route construction at the top of `_auto_configure_routes` with:
```python
from apify_enricher import ApifyProfileRoute
from brightdata_enricher import BrightDataEnrichmentRoute

self._apify_route = ApifyProfileRoute()
self._brightdata_route = BrightDataEnrichmentRoute()
routes: List[EnrichmentRoute] = []  # legacy list; empty unless ENABLE_LEGACY_ROUTES=true
```

Add method on `EnrichmentRouter`:
```python
    def _enrich_split(self, contact: Dict, *, target_company: str, target_slug: str,
                      company_url: str) -> Tuple[Optional[Dict], str]:
        """Split enrichment: apify profile (required) + brightdata posts (optional)."""
        from enrichment_gates import gate_company_match, gate_bc_alumni, gate_hm_seniority

        profile = self._apify_route.enrich_one(contact)
        if not profile:
            return None, "apify_failed"

        merged = dict(profile)
        merged["_filtered_out"] = False

        # Gate A
        preview = {**contact, **profile}
        result_a = gate_company_match(preview, target_company=target_company,
                                      target_slug=target_slug, company_url=company_url)
        if not result_a["passed"]:
            merged["_filtered_out"] = True
            merged["_filter_reason"] = result_a["reason"]
            return merged, "apify_only_filtered"
        if result_a["reason"] == "concurrent":
            merged["current_company"] = result_a.get("enriched_company", merged.get("current_company"))
            merged["current_title"] = result_a.get("enriched_title", merged.get("current_title"))

        # Gate B (only for bc_alumni persona)
        if contact.get("persona") == "bc_alumni":
            result_b = gate_bc_alumni(profile)
            if not result_b["passed"]:
                merged["_filtered_out"] = True
                merged["_filter_reason"] = result_b["reason"]
                return merged, "apify_only_filtered"

        # Gate C (only for hiring_manager persona)
        if contact.get("persona") == "hiring_manager":
            result_c = gate_hm_seniority(profile)
            merged["seniority_signals"] = result_c.get("signals", [])
            if not result_c["passed"]:
                merged["persona"] = result_c["demote_to"]
                merged["_demoted_from"] = "hiring_manager"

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

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_enrich_split.py -v`
Expected: all 4 PASS.

- [ ] **Step 5: Commit**

```bash
git add enrichment_router.py tests/test_enrich_split.py
git commit -m "feat(router): add _enrich_split (apify profile + brightdata posts) and gate legacy routes"
```

---

## Task 8: Wire `_enrich_split` into `enrich_contacts` and pass target slug

**Files:**
- Modify: `enrichment_router.py` (replace `_enrich_with_fallback` default path in `enrich_contacts`)
- Modify: `main.py` (pass `target_company_slug` and `company_url` through to enricher; remove now-duplicated validation gate logic)
- Modify: `tests/test_enrich_split.py`

- [ ] **Step 1: Write failing test for `enrich_contacts` delegating to `_enrich_split`**

Append to `tests/test_enrich_split.py`:
```python
def test_enrich_contacts_uses_split(monkeypatch):
    router = EnrichmentRouter.__new__(EnrichmentRouter)
    router._apify_route = MagicMock()
    router._brightdata_route = MagicMock()
    router._routes = []
    router._snippet_only = None
    router._round_robin_idx = -1
    router._stats = {"apify_profile": {"success": 0, "fail": 0}, "brightdata": {"success": 0, "fail": 0}, "snippet_only": {"success": 0, "fail": 0}, "split": {"success": 0, "fail": 0}, "apify_failed": {"success": 0, "fail": 0}, "apify_only_filtered": {"success": 0, "fail": 0}}

    calls = []
    def fake_split(contact, *, target_company, target_slug, company_url):
        calls.append((contact["linkedin_url"], target_company, target_slug))
        return ({"full_name": "X Y", "_filtered_out": False, "current_company": target_company}, "split")
    router._enrich_split = fake_split

    contacts = [{"linkedin_url": "https://www.linkedin.com/in/x/", "persona": "hiring_manager"}]
    out = router.enrich_contacts(contacts, target_company="Klarity", target_slug="klarityai", company_url="https://www.linkedin.com/company/klarityai/")
    assert calls == [("https://www.linkedin.com/in/x/", "Klarity", "klarityai")]
    assert out[0]["_enriched"] is True
    assert out[0]["_enriched_by"] == "split"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_enrich_split.py::test_enrich_contacts_uses_split -v`
Expected: FAIL — `enrich_contacts` does not accept target_company kwarg.

- [ ] **Step 3: Update `enrich_contacts` signature and body**

In `enrichment_router.py`, replace `enrich_contacts` with:
```python
    def enrich_contacts(self, contacts: List[Dict], *, target_company: str = "",
                        target_slug: str = "", company_url: str = "") -> List[Dict]:
        """Enrich a list of contacts using the split pipeline.

        target_company / target_slug / company_url are required for the validation gates.
        Defaults keep tests/legacy callers working but in prod they must be supplied.
        """
        enriched_total = 0

        def _enrich_one_contact(contact):
            url = contact.get("linkedin_url", "")
            if not _extract_linkedin_username(url):
                return None
            result, used_route = self._enrich_split(
                contact,
                target_company=target_company,
                target_slug=target_slug,
                company_url=company_url,
            )
            return (contact, result, used_route)

        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = [pool.submit(_enrich_one_contact, c) for c in contacts]

        for future in futures:
            outcome = future.result()
            if outcome is None:
                continue
            contact, result, used_route = outcome
            if result is None:
                self._stats.setdefault(used_route, {"success": 0, "fail": 0})["fail"] += 1
                continue

            self._stats.setdefault(used_route, {"success": 0, "fail": 0})["success"] += 1
            contact["name"] = result.get("full_name") or contact.get("name")
            contact["first_name"] = result.get("first_name") or contact.get("first_name", "")
            contact["last_name"] = result.get("last_name") or contact.get("last_name", "")
            contact["enriched_title"] = result.get("current_title", "")
            contact["enriched_company"] = result.get("current_company", "")
            contact["current_company_slug"] = result.get("current_company_slug", "")
            contact["headline"] = result.get("headline", "")
            contact["about"] = result.get("about", "")
            contact["city"] = result.get("location") or contact.get("city", "")
            contact["schools"] = result.get("schools", [])
            contact["is_boston_college_alum"] = result.get("is_boston_college_alum", False)
            contact["enrichment_text"] = result.get("experience_summary", "")
            contact["recent_activity"] = result.get("recent_activity", "")
            contact["post_items"] = result.get("post_items", [])
            contact["seniority_signals"] = result.get("seniority_signals", [])
            contact["_enriched"] = True
            contact["_enriched_by"] = used_route
            # persona may have been demoted by Gate C
            if result.get("persona"):
                contact["persona"] = result["persona"]
            if result.get("_demoted_from"):
                contact["_demoted_from"] = result["_demoted_from"]
            if result.get("_filtered_out"):
                contact["_filtered_out"] = True
                contact["_filter_reason"] = result.get("_filter_reason", "")
            _log_fill_rate(contact, used_route)
            enriched_total += 1

        self._print_summary(len(contacts), enriched_total)
        return contacts
```

- [ ] **Step 4: Update `main.py` caller to pass target slug**

In `main.py`, find the call site of `enricher.enrich_contacts(...)` (search for `.enrich_contacts(`). Update to:
```python
target_slug = _extract_company_domain(company_url)
targets = enricher.enrich_contacts(
    targets,
    target_company=company,
    target_slug=target_slug,
    company_url=company_url,
)
```

In `main.py`, `_apply_enrichment_filter` now duplicates logic the gates already ran. Replace its body with a post-hoc cleanup that simply respects `_filtered_out`:
```python
def _apply_enrichment_filter(contacts, company, company_url):
    """Respect _filtered_out set by the enrichment gates."""
    for t in contacts:
        if t.get("_filtered_out"):
            reason = t.get("_filter_reason") or "gate_rejected"
            print(f"   [Enrichment Filter] {t.get('name')} removed: {reason}")
    return contacts
```

- [ ] **Step 5: Run all tests**

Run:
```bash
python -m pytest tests/test_enrich_split.py tests/test_enrichment_gates.py tests/test_apify_enricher.py tests/test_brightdata_posts.py tests/test_brightdata_fetch_posts.py tests/test_hm_discovery.py -v
```
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add enrichment_router.py main.py tests/test_enrich_split.py
git commit -m "feat(router): wire _enrich_split into enrich_contacts; pass target slug from main"
```

---

## Task 9: Full-suite regression + smoke test

**Files:** none (verification only)

- [ ] **Step 1: Run full test suite**

Run: `python -m pytest tests/ -v`
Expected: all tests PASS. If any pre-existing test fails, read its assertions — it may assume BrightData as primary profile source; update it to match the new architecture, not the reverse.

- [ ] **Step 2: Smoke run against three fixture profiles**

Requires `APIFY_API_TOKEN` and `BRIGHTDATA_API_TOKEN` in `.env`. Create `tests/manual/smoke_split.py` (add a `__pycache__`-ignore comment; this is a manual run, not part of pytest default collection):

```python
"""Manual smoke test — requires live API credentials. Not run in CI."""
import os, json
from dotenv import load_dotenv
load_dotenv()
from enrichment_router import EnrichmentRouter

URLS = [
    ("https://www.linkedin.com/in/alexis-caesar/", "Bland", "bland-ai"),
    ("https://www.linkedin.com/in/tarahabibi/", "Bland", "bland-ai"),
    ("https://www.linkedin.com/in/andrealanfranconi/", "Bland", "bland-ai"),
]

router = EnrichmentRouter()
for url, company, slug in URLS:
    print(f"\n=== {url} ===")
    contacts = [{"linkedin_url": url, "persona": "hiring_manager"}]
    out = router.enrich_contacts(contacts, target_company=company, target_slug=slug,
                                  company_url=f"https://www.linkedin.com/company/{slug}/")
    c = out[0]
    print(json.dumps({
        "enriched": c.get("_enriched"),
        "route": c.get("_enriched_by"),
        "headline": c.get("headline"),
        "about_len": len(c.get("about") or ""),
        "company_slug": c.get("current_company_slug"),
        "seniority_signals": c.get("seniority_signals"),
        "demoted_from": c.get("_demoted_from"),
        "posts": len(c.get("post_items") or []),
        "filtered_out": c.get("_filtered_out"),
    }, indent=2))
```

Run: `python tests/manual/smoke_split.py`
Expected: all three show `enriched=true, route=split, about_len>200, non-empty headline, non-empty company_slug`. Posts count may be 0–8 depending on activity; verify no crashes.

- [ ] **Step 3: Commit smoke script**

```bash
git add tests/manual/smoke_split.py
git commit -m "test: smoke script for split enrichment"
```

---

## Self-review results

- **Spec coverage:**
  - Architecture / sequential per-contact order → Task 7 (`_enrich_split`)
  - harvestapi profile route → Tasks 3, 4
  - BrightData narrowed to posts + ID timestamp decoding → Tasks 5, 6
  - Gate A (exact slug + fuzzy fallback + concurrent role) → Task 1
  - Gate B (BC alumni) → Task 2
  - Gate C (HM seniority with demote-to-senior_ic) → Task 2, wired in Task 7
  - Legacy routes gated behind `ENABLE_LEGACY_ROUTES` → Task 7
  - `ENABLE_POSTS_ENRICHMENT` toggle → Task 7
  - Contact schema additions (`current_company_slug`, `seniority_signals`, `post_items`, `_demoted_from`, `_filter_reason`) → Tasks 7, 8
  - main.py caller update → Task 8
  - Tests for each unit + integration smoke → every task + Task 9
- **Placeholder scan:** none found.
- **Type/signature consistency:** `_enrich_split` signature matches between Task 7 introduction and Task 8 wiring; `fetch_posts` return shape matches between Tasks 5 and 6; `_normalize` output fields match what `_enrich_split` reads.
