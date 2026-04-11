"""Stage 1.5: LinkedIn Profile Enrichment via Paid API (Netrows / Bright Data / Apollo).

Pluggable paid API fallback. Zero ban risk — provider handles all scraping.
Only activates when PAID_ENRICHMENT_API_KEY is set in .env.

Supported providers (set PAID_ENRICHMENT_PROVIDER):
  - "netrows"    (~€0.005/profile, 48+ endpoints) — default
  - "brightdata" (Bright Data LinkedIn Scraper — legally survived Meta lawsuit)
  - "apollo"     (Apollo.io, proprietary DB, free tier 10K/mo)

This route is intentionally reserved for high-value contacts (bc_alumni,
hiring_manager) that all free routes failed on.
"""

import os
import time
from typing import Dict, Optional

import requests

from enrichment_router import (
    CircuitBreaker,
    DailyQuota,
    EnrichmentRoute,
    SafeRateLimiter,
    _extract_linkedin_username,
)


class PaidAPIEnrichmentRoute(EnrichmentRoute):
    """Paid API enrichment with pluggable provider backend."""

    name = "paid_api"

    def __init__(self):
        self._api_key = os.getenv("PAID_ENRICHMENT_API_KEY", "")
        self._provider = os.getenv("PAID_ENRICHMENT_PROVIDER", "netrows").lower()
        self._circuit_breaker = CircuitBreaker(threshold=3, reset_timeout=300.0)
        self._quota = DailyQuota("paid_api", daily_limit=500)
        self._rate_limiter = SafeRateLimiter(base_delay=1.0, jitter_pct=0.3,
                                             hourly_cap=200, daily_cap=500)

    def enrich_one(self, contact: Dict) -> Optional[Dict]:
        url = contact.get("linkedin_url", "")
        username = _extract_linkedin_username(url)
        if not username:
            return None

        try:
            if self._provider == "netrows":
                return self._netrows(url)
            elif self._provider == "brightdata":
                return self._brightdata(url)
            elif self._provider == "apollo":
                return self._apollo(contact)
            else:
                print(f"   [PaidAPI] Unknown provider '{self._provider}'")
                return None
        except Exception as e:
            print(f"   [PaidAPI/{self._provider}] Error for {username}: {e}")
            self._circuit_breaker.record_failure()
            return None

    def _netrows(self, linkedin_url: str) -> Optional[Dict]:
        resp = requests.get(
            "https://api.netrows.com/v1/linkedin/profile",
            headers={"Authorization": f"Bearer {self._api_key}"},
            params={"url": linkedin_url},
            timeout=30,
        )
        if resp.status_code != 200:
            print(f"   [PaidAPI/netrows] HTTP {resp.status_code}: {resp.text[:120]}")
            self._circuit_breaker.record_failure()
            return None
        data = resp.json()
        return self._normalize(data)

    def _brightdata(self, linkedin_url: str) -> Optional[Dict]:
        resp = requests.post(
            "https://api.brightdata.com/datasets/v3/trigger",
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            json=[{"url": linkedin_url}],
            timeout=30,
        )
        if resp.status_code not in (200, 202):
            print(f"   [PaidAPI/brightdata] HTTP {resp.status_code}: {resp.text[:120]}")
            self._circuit_breaker.record_failure()
            return None
        data = resp.json()
        return self._normalize(data)

    def _apollo(self, contact: Dict) -> Optional[Dict]:
        # Apollo enriches by name+company, not by LinkedIn URL directly
        resp = requests.post(
            "https://api.apollo.io/api/v1/people/match",
            headers={
                "x-api-key": self._api_key,
                "Content-Type": "application/json",
            },
            json={
                "first_name": contact.get("first_name", ""),
                "last_name": contact.get("last_name", ""),
                "organization_name": contact.get("company", ""),
                "linkedin_url": contact.get("linkedin_url", ""),
            },
            timeout=30,
        )
        if resp.status_code != 200:
            print(f"   [PaidAPI/apollo] HTTP {resp.status_code}: {resp.text[:120]}")
            self._circuit_breaker.record_failure()
            return None
        person = resp.json().get("person", {})
        if not person:
            return None
        return self._normalize_apollo(person)

    def _normalize(self, data: Dict) -> Optional[Dict]:
        """Normalize Netrows/Bright Data response to our standard schema."""
        if not data:
            return None
        schools = data.get("education") or []
        if isinstance(schools, list):
            school_names = [
                s.get("school_name") or s.get("schoolName") or s.get("name", "")
                for s in schools
            ]
        else:
            school_names = []
        school_names = [s for s in school_names if s]
        is_bc = any("boston college" in s.lower() for s in school_names)

        exp = data.get("experience") or []
        current = next(
            (e for e in exp if not e.get("end_date") and not e.get("endDate")),
            exp[0] if exp else {}
        )

        return {
            "full_name": data.get("full_name") or data.get("name") or "",
            "first_name": data.get("first_name") or "",
            "last_name": data.get("last_name") or "",
            "headline": data.get("headline") or "",
            "current_title": current.get("title") or "",
            "current_company": current.get("company") or current.get("companyName") or "",
            "location": data.get("location") or data.get("city") or "",
            "schools": school_names,
            "is_boston_college_alum": is_bc,
            "experience_summary": " | ".join(
                f"{e.get('title','')} @ {e.get('company', e.get('companyName',''))}"
                for e in exp[:4]
                if e.get("title")
            ),
        }

    def _normalize_apollo(self, person: Dict) -> Optional[Dict]:
        """Normalize Apollo.io person response."""
        schools = [org.get("name", "") for org in (person.get("employment_history") or [])
                   if org.get("kind") == "education"]
        is_bc = any("boston college" in s.lower() for s in schools)

        emp = [e for e in (person.get("employment_history") or []) if e.get("kind") == "full_time"]
        current = emp[0] if emp else {}

        return {
            "full_name": person.get("name") or "",
            "first_name": person.get("first_name") or "",
            "last_name": person.get("last_name") or "",
            "headline": person.get("headline") or "",
            "current_title": current.get("title") or "",
            "current_company": current.get("organization_name") or "",
            "location": person.get("city") or "",
            "schools": schools,
            "is_boston_college_alum": is_bc,
            "experience_summary": " | ".join(
                f"{e.get('title','')} @ {e.get('organization_name','')}"
                for e in emp[:4]
                if e.get("title")
            ),
        }

    def is_available(self) -> bool:
        return (
            bool(self._api_key) and
            not self._circuit_breaker.is_open and
            self._quota.can_use()
        )

    @property
    def remaining_today(self) -> int:
        return self._quota.remaining
