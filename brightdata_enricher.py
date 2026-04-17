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
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional

import requests

_POST_MAX_AGE_DAYS = 30
_POST_MAX_COUNT = 8
_POST_TEXT_CAP = 500
_EXCLUDE_INTERACTIONS = ("likes", "liked", "reacted", "commented", "commented on", "follows", "followed")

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

    def fetch_posts(self, contact: Dict) -> Optional[Dict]:
        """Posts-only fetch. Returns {"post_items": [...], "recent_activity": str} or None on failure."""
        url = contact.get("linkedin_url", "")
        username = _extract_linkedin_username(url)
        if not username:
            return None
        canonical = f"https://www.linkedin.com/in/{username}"
        try:
            snap_id = self._trigger_snapshot(canonical)
            if not snap_id:
                self._circuit_breaker.record_failure()
                return None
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

    @staticmethod
    def _extract_title_from_position(position: str, company: str) -> str:
        """Extract job title from BrightData's 'position' field.

        BrightData format: "Shift Coördinator @ Pfizer"
        We want just: "Shift Coördinator"
        """
        if not position:
            return ""
        # Strip " @ Company" suffix if present
        for sep in (" @ ", " at ", " - "):
            if sep in position:
                return position.split(sep)[0].strip()
        # If company name appears at end, strip it
        if company and position.lower().endswith(company.lower()):
            return position[: -len(company)].rstrip(" -@|").strip()
        return position

    @staticmethod
    def _extract_recent_activity(data: Dict, max_items: int = 3) -> str:
        """Extract recent LinkedIn activity/posts as a short summary."""
        activity = data.get("activity") or []
        if not activity:
            return ""
        snippets = []
        for item in activity[:max_items]:
            text = item.get("title") or ""
            if text:
                # Truncate long posts to first 150 chars
                snippets.append(text[:150].rstrip() + ("..." if len(text) > 150 else ""))
        return " || ".join(snippets)

    def _normalize(self, data: Dict) -> Optional[Dict]:
        """Normalize Bright Data LinkedIn profile response to our standard schema.

        Key BrightData field names (from live API response):
          - position               : headline string, e.g. "Shift Coördinator @ Pfizer"
          - about                  : LinkedIn "About" section (self-written bio)
          - activity               : recent posts/interactions
          - current_company_name   : plain string for current company
          - current_company        : nested dict {name, link, company_id, location}
          - experience[i].company  : company name (string)
          - experience[i].title    : company name (NOT job title — BrightData quirk)
          - education[i].url       : LinkedIn school URL (school name must be parsed)
          - education[i].title     : school name (string)
        """
        if not data:
            return None

        # --- Education ---
        education: List[Dict] = data.get("education") or []
        school_names = []
        for entry in education:
            # Try the title field first (BrightData often puts school name here)
            school_from_title = entry.get("title") or ""
            name = self._school_name_from_edu_entry(entry)
            if not name and school_from_title:
                name = school_from_title
            elif not name:
                pass
            if name:
                school_names.append(name)
        is_bc = any("boston college" in s.lower() for s in school_names)

        # --- Current company (use top-level string field first) ---
        current_company = (
            data.get("current_company_name")                          # plain string ✓
            or self._extract_company_str(data.get("current_company")) # nested dict fallback
            or ""
        )

        # --- Headline / position (BrightData calls it "position", not "headline") ---
        headline = data.get("position") or data.get("headline") or ""

        # --- Current title ---
        # BrightData's experience[].title is often the COMPANY name, not job title.
        # The real title lives in the top-level "position" field.
        # Priority: position (parsed) > experience fields > fallback
        current_title = self._extract_title_from_position(
            data.get("position") or "", current_company
        )
        if not current_title:
            experience: List[Dict] = data.get("experience") or data.get("experiences") or []
            current = next(
                (e for e in experience if not e.get("end_date") and not e.get("to_date")),
                experience[0] if experience else {},
            )
            current_title = (
                current.get("position")
                or data.get("current_title")
                or ""
            )
        else:
            experience = data.get("experience") or data.get("experiences") or []

        # --- Experience summary (top 4 roles) ---
        # Use company field for company name; avoid experience[].title (it's company name)
        exp_parts = []
        for e in experience[:4]:
            company_str = self._extract_company_str(
                e.get("company") or e.get("companyName") or e.get("company_name")
            )
            role_str = e.get("position") or ""
            # If no position field, try duration as a signal this is a real entry
            if not role_str and not company_str:
                continue
            if role_str:
                exp_parts.append(f"{role_str} @ {company_str}" if company_str else role_str)
            elif company_str:
                exp_parts.append(company_str)
        exp_summary = " | ".join(exp_parts)

        # --- About section ---
        about = data.get("about") or ""

        # --- Recent activity ---
        recent_activity = self._extract_recent_activity(data)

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
            "headline": headline,
            "about": about,
            "current_title": current_title,
            "current_company": current_company,
            "location": data.get("location") or data.get("city") or "",
            "schools": school_names,
            "is_boston_college_alum": is_bc,
            "experience_summary": exp_summary,
            "recent_activity": recent_activity,
        }
