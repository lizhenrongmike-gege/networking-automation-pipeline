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

    def _fetch_profile(self, canonical_url: str) -> Dict:
        start = requests.post(
            f"{_BASE_URL}/acts/{self._actor}/runs",
            params={"token": self._token},
            json={
                "profileScraperMode": "Profile details no email ($4 per 1k)",
                "queries": [canonical_url],
                "maxItems": 1,
            },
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
