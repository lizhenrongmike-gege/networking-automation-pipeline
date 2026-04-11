"""Stage 1.5: LinkedIn Profile Enrichment via Bright Data REST API.

Uses the Bright Data web_data_linkedin_person_profile dataset to fetch
structured LinkedIn data — no LinkedIn account required.

Requires:
    BRIGHTDATA_API_TOKEN=<your token>  in .env

Free tier: 5,000 requests/month
Paid tier: $0.0015/profile (~$1.50 per 1,000)
Dataset ID: gd_l1viktl72bvl7bjuj0

Flow:
    POST /datasets/v3/trigger  →  {"snapshot_id": "snap_xxx"}
    poll GET /datasets/v3/snapshot/{id}  until status == "ready"
    data is returned inline in the snapshot response (format=json)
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

_DATASET_ID = "gd_l1viktl72bvl7bjuj0"
_BASE_URL = "https://api.brightdata.com"
_POLL_INTERVAL = 5      # seconds between status checks
_POLL_TIMEOUT = 120     # max seconds to wait for a snapshot


class BrightDataEnrichmentRoute(EnrichmentRoute):
    """Bright Data LinkedIn Person Profile enrichment (no LinkedIn account needed)."""

    name = "brightdata"

    def __init__(self):
        self._token = os.getenv("BRIGHTDATA_API_TOKEN", "")
        self._circuit_breaker = CircuitBreaker(threshold=3, reset_timeout=300.0)
        # 5,000 free/month ≈ 166/day; keep a comfortable daily cap
        self._quota = DailyQuota("brightdata", daily_limit=150)
        # Paid API — no scraping risk, so minimal delay needed
        self._rate_limiter = SafeRateLimiter(
            base_delay=1.5, jitter_pct=0.2, hourly_cap=120, daily_cap=150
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

        # Normalize URL to canonical linkedin.com/in/... form
        canonical_url = f"https://www.linkedin.com/in/{username}"

        try:
            snapshot_id = self._trigger_snapshot(canonical_url)
            if not snapshot_id:
                self._circuit_breaker.record_failure()
                return None

            raw = self._poll_snapshot(snapshot_id)
            if raw is None:
                self._circuit_breaker.record_failure()
                return None

            result = self._normalize(raw)
            if result:
                self._circuit_breaker.record_success()
                self._quota.record_use()
                self._rate_limiter.record_use()
            else:
                self._circuit_breaker.record_failure()
            return result

        except requests.exceptions.Timeout:
            print(f"   [BrightData] Timeout for {username}")
            self._circuit_breaker.record_failure()
            return None
        except Exception as e:
            print(f"   [BrightData] Error for {username}: {e}")
            self._circuit_breaker.record_failure()
            return None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _trigger_snapshot(self, linkedin_url: str) -> Optional[str]:
        """POST trigger request → return snapshot_id."""
        resp = requests.post(
            f"{_BASE_URL}/datasets/v3/trigger",
            headers={
                "Authorization": f"Bearer {self._token}",
                "Content-Type": "application/json",
            },
            params={
                "dataset_id": _DATASET_ID,
                "include_errors": "true",
                "format": "json",
            },
            json=[{"url": linkedin_url}],
            timeout=30,
        )

        if resp.status_code not in (200, 202):
            print(f"   [BrightData] Trigger HTTP {resp.status_code}: {resp.text[:200]}")
            if resp.status_code in (401, 403):
                self._circuit_breaker.trip()
            return None

        data = resp.json()
        snapshot_id = data.get("snapshot_id")
        if not snapshot_id:
            print(f"   [BrightData] No snapshot_id in response: {data}")
            return None

        return snapshot_id

    def _poll_snapshot(self, snapshot_id: str) -> Optional[Dict]:
        """Poll until snapshot is ready, return first profile record."""
        deadline = time.time() + _POLL_TIMEOUT
        url = f"{_BASE_URL}/datasets/v3/snapshot/{snapshot_id}"
        headers = {"Authorization": f"Bearer {self._token}"}

        while time.time() < deadline:
            resp = requests.get(url, headers=headers, params={"format": "json"}, timeout=30)

            if resp.status_code == 200:
                payload = resp.json()

                # Bright Data wraps results in {"status": "ready", "data": [...]}
                # or returns the array directly once ready
                if isinstance(payload, list):
                    if not payload:
                        return None
                    record = payload[0]
                    # Check for error records (e.g. dead_page, private profiles)
                    if record.get("error"):
                        print(f"   [BrightData] Profile error: {record['error']}")
                        return None
                    return record

                status = payload.get("status", "")
                if status in ("ready", "done", "completed"):
                    records = payload.get("data") or payload.get("records") or []
                    return records[0] if records else None
                elif status in ("running", "pending", "initializing", ""):
                    # Still processing — keep polling
                    time.sleep(_POLL_INTERVAL)
                    continue
                elif status == "failed":
                    err = payload.get("errors") or payload.get("error") or "unknown"
                    print(f"   [BrightData] Snapshot {snapshot_id} failed: {err}")
                    return None
                else:
                    print(f"   [BrightData] Unknown status '{status}' for {snapshot_id}")
                    time.sleep(_POLL_INTERVAL)
                    continue

            elif resp.status_code == 202:
                # Still processing
                time.sleep(_POLL_INTERVAL)
                continue
            else:
                print(f"   [BrightData] Poll HTTP {resp.status_code}: {resp.text[:120]}")
                return None

        print(f"   [BrightData] Timed out waiting for snapshot {snapshot_id}")
        return None

    @staticmethod
    def _extract_company_str(value) -> str:
        """Extract a company name from either a plain string or a Bright Data company dict."""
        if not value:
            return ""
        if isinstance(value, dict):
            return value.get("name") or value.get("company_name") or ""
        return str(value)

    @staticmethod
    def _school_name_from_edu_entry(entry: Dict) -> str:
        """Extract school name from a BrightData education entry.

        BrightData education entries have no plain 'school' string field.
        The institution name must be extracted from the LinkedIn school URL:
            https://www.linkedin.com/school/boston-college/  →  "Boston College"
        Falls back to description text if URL is absent.
        """
        import re as _re
        url = entry.get("url") or ""
        match = _re.search(r'linkedin\.com/school/([^/?#]+)', url)
        if match:
            slug = match.group(1).rstrip('/')
            # Convert URL slug to readable name: "boston-college" → "Boston College"
            return slug.replace('-', ' ').title()
        # Fallback: description sometimes contains school name
        desc = entry.get("description") or ""
        return desc[:80] if desc else ""

    def _normalize(self, data: Dict) -> Optional[Dict]:
        """Normalize Bright Data LinkedIn profile response to our standard schema.

        Key BrightData field names (discovered from live response):
          - current_company_name   : plain string for current company
          - current_company        : nested dict {name, link, company_id, location}
          - education[i].url       : LinkedIn school URL (school name must be parsed)
          - education[i].title     : degree/field of study (NOT the school name)
          - experience             : may be empty on free-tier responses
        """
        if not data:
            return None

        # --- Education ---
        education: List[Dict] = data.get("education") or []
        school_names = []
        for entry in education:
            name = self._school_name_from_edu_entry(entry)
            if name:
                school_names.append(name)
        is_bc = any("boston college" in s.lower() for s in school_names)

        # --- Current company (use top-level string field first) ---
        current_company = (
            data.get("current_company_name")                          # plain string ✓
            or self._extract_company_str(data.get("current_company")) # nested dict fallback
            or ""
        )

        # --- Current title (experience may be empty on free tier) ---
        experience: List[Dict] = data.get("experience") or data.get("experiences") or []
        current = next(
            (e for e in experience if not e.get("end_date") and not e.get("to_date")),
            experience[0] if experience else {},
        )
        current_title = (
            current.get("title")
            or current.get("position")
            or data.get("position")
            or data.get("current_title")
            or ""
        )

        # --- Experience summary (top 4 roles) ---
        exp_summary = " | ".join(
            f"{e.get('title') or e.get('position', '')} @ "
            f"{self._extract_company_str(e.get('company') or e.get('companyName') or e.get('company_name'))}"
            for e in experience[:4]
            if e.get("title") or e.get("position")
        )

        # --- Name ---
        full_name = (
            data.get("full_name")
            or data.get("name")
            or f"{data.get('first_name', '')} {data.get('last_name', '')}".strip()
        )

        return {
            "full_name": full_name,
            "first_name": data.get("first_name") or "",
            "last_name": data.get("last_name") or "",
            "headline": data.get("headline") or "",
            "current_title": current_title,
            "current_company": current_company,
            "location": data.get("location") or data.get("city") or "",
            "schools": school_names,
            "is_boston_college_alum": is_bc,
            "experience_summary": exp_summary,
        }
