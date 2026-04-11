"""Stage 1.5: LinkedIn Profile Enrichment via Voyager API (tomquirk/linkedin-api).

Uses LinkedIn's internal Voyager REST API (the same API the mobile app uses).
Returns structured data directly — no LLM parsing needed.

Shares AccountHealthTracker with MCPEnrichmentRoute when both use the same
LINKEDIN_EMAIL, so a rate limit on MCP automatically backs off Voyager too.
"""

import os
import time
from typing import Dict, List, Optional

from enrichment_router import (
    AccountHealthTracker,
    CircuitBreaker,
    DailyQuota,
    EnrichmentRoute,
    SafeRateLimiter,
    _extract_linkedin_username,
)


def _build_experience_summary(profile: Dict) -> str:
    parts = []
    for exp in (profile.get("experience") or [])[:4]:
        company = (exp.get("companyName") or "").strip()
        title = (exp.get("title") or "").strip()
        if title and company:
            parts.append(f"{title} @ {company}")
        elif title:
            parts.append(title)
    return " | ".join(parts)


def _current_title(profile: Dict) -> str:
    for exp in (profile.get("experience") or []):
        if exp.get("timePeriod", {}).get("endDate") is None:
            return (exp.get("title") or "").strip()
    return ""


def _current_company(profile: Dict) -> str:
    for exp in (profile.get("experience") or []):
        if exp.get("timePeriod", {}).get("endDate") is None:
            return (exp.get("companyName") or "").strip()
    return ""


class VoyagerEnrichmentRoute(EnrichmentRoute):
    """Enrich via LinkedIn's internal Voyager API using tomquirk/linkedin-api."""

    name = "voyager"

    def __init__(self):
        self._email = os.getenv("LINKEDIN_EMAIL", "")
        self._password = os.getenv("LINKEDIN_PASSWORD", "")
        # Share account-level circuit breaker with MCP route (same credentials)
        self._account_health = AccountHealthTracker.for_account(self._email)
        self._circuit_breaker = CircuitBreaker(threshold=3, reset_timeout=600.0)
        self._quota = DailyQuota("voyager", daily_limit=50)
        self._rate_limiter = SafeRateLimiter(base_delay=6.0, jitter_pct=0.4,
                                             hourly_cap=20, daily_cap=50)
        self._api = None  # lazy-init to avoid login on import

    def _get_api(self):
        if self._api is None:
            from linkedin_api import Linkedin  # pip install linkedin-api
            self._api = Linkedin(self._email, self._password)
        return self._api

    def enrich_one(self, contact: Dict) -> Optional[Dict]:
        username = _extract_linkedin_username(contact.get("linkedin_url", ""))
        if not username:
            return None

        if not self._rate_limiter.can_proceed():
            print(f"   [Voyager] Hourly cap reached, skipping {username}.")
            return None

        try:
            api = self._get_api()
            profile = api.get_profile(username)

            if not profile:
                self._circuit_breaker.record_failure()
                return None

            schools = [
                edu.get("schoolName", "")
                for edu in (profile.get("education") or [])
                if edu.get("schoolName")
            ]
            is_bc = any("boston college" in s.lower() for s in schools)

            result = {
                "full_name": f"{profile.get('firstName', '')} {profile.get('lastName', '')}".strip(),
                "first_name": profile.get("firstName", ""),
                "last_name": profile.get("lastName", ""),
                "headline": profile.get("headline", ""),
                "current_title": _current_title(profile),
                "current_company": _current_company(profile),
                "location": profile.get("locationName", ""),
                "schools": schools,
                "is_boston_college_alum": is_bc,
                "experience_summary": _build_experience_summary(profile),
            }

            self._circuit_breaker.record_success()
            self._account_health.record_success()
            self._quota.record_use()
            self._rate_limiter.record_use()
            delay = self._rate_limiter.next_delay()
            time.sleep(delay)
            return result

        except Exception as e:
            err = str(e)
            if any(kw in err.lower() for kw in ("429", "challenge", "captcha", "checkpoint")):
                print(f"   [Voyager] Account-level issue for {username}: {err[:80]}")
                self._account_health.trip()
                self._circuit_breaker.trip()
            else:
                print(f"   [Voyager] Error for {username}: {err[:80]}")
                self._circuit_breaker.record_failure()
            return None

    def is_available(self) -> bool:
        return (
            bool(self._email) and
            bool(self._password) and
            not self._circuit_breaker.is_open and
            not self._account_health.breaker.is_open and
            self._quota.can_use()
        )

    @property
    def remaining_today(self) -> int:
        return self._quota.remaining
