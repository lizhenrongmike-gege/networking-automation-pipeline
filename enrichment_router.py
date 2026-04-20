"""Multi-route LinkedIn enrichment with circuit breakers, daily quotas, and safe rate limiting.

Routes (in priority order):
  1. BrightDataEnrichmentRoute — Bright Data REST API (no LinkedIn account needed, ~$0.0015/profile)
  2. MCPEnrichmentRoute        — Patchright browser via linkedin-mcp-server (free, moderate risk)
  3. VoyagerEnrichmentRoute    — LinkedIn internal API via tomquirk/linkedin-api (free, moderate risk)
  4. PaidAPIEnrichmentRoute    — Pluggable paid API (Netrows/Apollo, zero ban risk)
  5. SnippetOnlyRoute          — Passthrough (no enrichment, always available)

MCP and Voyager share an AccountHealthTracker when they use the same LinkedIn credentials,
so a rate limit on one route backs off the other automatically.
"""

import json
import os
from route_config import is_route_enabled
import random
import re
import time
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Dict, List, Optional, Tuple

_QUOTA_PATH = os.path.join(os.path.dirname(__file__), "data", "quota_state.json")
_FILL_LOG_PATH = os.getenv(
    "FILL_RATE_LOG_PATH",
    os.path.join(os.path.dirname(__file__), "data", "enrichment_fill_log.jsonl"),
)


def _log_fill_rate(contact: dict, route: str) -> None:
    """Append a one-line JSON record for each enriched contact so we can
    measure field population rates after a run. No-op if FILL_RATE_TEST unset."""
    if not os.getenv("FILL_RATE_TEST"):
        return
    try:
        about = contact.get("about") or ""
        activity = contact.get("recent_activity") or ""
        exp = contact.get("enrichment_text") or ""
        schools = contact.get("schools") or []
        record = {
            "name": contact.get("name"),
            "persona": contact.get("persona"),
            "route": route,
            "has_headline": bool(contact.get("headline")),
            "has_about": bool(about),
            "has_recent_activity": bool(activity),
            "has_experience_summary": bool(exp),
            "has_schools": bool(schools),
            "headline_len": len(contact.get("headline") or ""),
            "about_len": len(about),
            "activity_len": len(activity),
            "exp_len": len(exp),
            "schools_count": len(schools),
            "is_bc_alum": bool(contact.get("is_boston_college_alum")),
        }
        os.makedirs(os.path.dirname(_FILL_LOG_PATH), exist_ok=True)
        with open(_FILL_LOG_PATH, "a") as f:
            f.write(json.dumps(record) + "\n")
    except Exception as _e:
        pass


# ---------------------------------------------------------------------------
# SafeRateLimiter
# ---------------------------------------------------------------------------

class SafeRateLimiter:
    """Human-like delay generator with jitter, hourly cap, and progressive slowdown."""

    def __init__(self, base_delay: float = 8.0, jitter_pct: float = 0.4,
                 hourly_cap: int = 25, daily_cap: int = 80):
        self.base_delay = base_delay
        self.jitter_pct = jitter_pct
        self.hourly_cap = hourly_cap
        self.daily_cap = daily_cap
        self._hourly_count = 0
        self._daily_count = 0
        self._hour_start = time.time()
        self._day_start = time.time()

    def next_delay(self) -> float:
        jitter = self.base_delay * self.jitter_pct
        delay = self.base_delay + random.uniform(-jitter, jitter)
        # Progressive slowdown: +0.5s per 10 profiles fetched today
        penalty = (self._daily_count // 10) * 0.5
        return max(delay + penalty, 3.0)

    def record_use(self):
        now = time.time()
        if now - self._hour_start > 3600:
            self._hourly_count = 0
            self._hour_start = now
        if now - self._day_start > 86400:
            self._daily_count = 0
            self._day_start = now
        self._hourly_count += 1
        self._daily_count += 1

    def can_proceed(self) -> bool:
        now = time.time()
        if now - self._hour_start > 3600:
            self._hourly_count = 0
            self._hour_start = now
        return self._hourly_count < self.hourly_cap


# ---------------------------------------------------------------------------
# CircuitBreaker
# ---------------------------------------------------------------------------

class CircuitBreaker:
    """CLOSED → OPEN after N failures → HALF_OPEN after reset_timeout → CLOSED on success."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"

    def __init__(self, threshold: int = 3, reset_timeout: float = 300.0):
        self._threshold = threshold
        self._reset_timeout = reset_timeout
        self._failure_count = 0
        self._state = self.CLOSED
        self._last_failure_time = 0.0

    def record_success(self):
        self._failure_count = 0
        self._state = self.CLOSED

    def record_failure(self):
        self._failure_count += 1
        self._last_failure_time = time.time()
        if self._failure_count >= self._threshold:
            self._state = self.OPEN

    def trip(self):
        """Immediately open the circuit breaker (e.g., on auth errors)."""
        self._failure_count = self._threshold
        self._last_failure_time = time.time()
        self._state = self.OPEN

    @property
    def is_open(self) -> bool:
        if self._state == self.OPEN:
            if time.time() - self._last_failure_time > self._reset_timeout:
                self._state = self.HALF_OPEN
                return False
            return True
        return False

    @property
    def state(self) -> str:
        _ = self.is_open  # trigger timeout check
        return self._state


# ---------------------------------------------------------------------------
# DailyQuota (persisted to disk)
# ---------------------------------------------------------------------------

class DailyQuota:
    """Per-route daily usage tracker persisted to data/quota_state.json."""

    def __init__(self, route_name: str, daily_limit: int):
        self.route_name = route_name
        self.daily_limit = daily_limit
        self._count = 0
        self._date = str(date.today())
        self._load()

    def _load(self):
        if not os.path.exists(_QUOTA_PATH):
            return
        try:
            with open(_QUOTA_PATH) as f:
                state = json.load(f)
            entry = state.get(self.route_name, {})
            if entry.get("date") == str(date.today()):
                self._count = entry.get("count", 0)
        except Exception:
            pass

    def _save(self):
        os.makedirs(os.path.dirname(_QUOTA_PATH), exist_ok=True)
        state = {}
        if os.path.exists(_QUOTA_PATH):
            try:
                with open(_QUOTA_PATH) as f:
                    state = json.load(f)
            except Exception:
                pass
        state[self.route_name] = {"count": self._count, "date": str(date.today())}
        with open(_QUOTA_PATH, "w") as f:
            json.dump(state, f, indent=2)

    def can_use(self) -> bool:
        if self._date != str(date.today()):
            self._count = 0
            self._date = str(date.today())
        return self._count < self.daily_limit

    def record_use(self):
        if self._date != str(date.today()):
            self._count = 0
            self._date = str(date.today())
        self._count += 1
        self._save()

    @property
    def remaining(self) -> int:
        if self._date != str(date.today()):
            return self.daily_limit
        return max(0, self.daily_limit - self._count)


# ---------------------------------------------------------------------------
# AccountHealthTracker — shared circuit breaker for same-credential routes
# ---------------------------------------------------------------------------

class AccountHealthTracker:
    """Shared circuit breaker for routes that use the same LinkedIn account.

    If the MCP route hits a rate limit on account X, the Voyager route (also
    using account X) should back off too.
    """

    _instances: Dict[str, "AccountHealthTracker"] = {}

    @classmethod
    def for_account(cls, email: str) -> "AccountHealthTracker":
        if email not in cls._instances:
            cls._instances[email] = cls(email)
        return cls._instances[email]

    def __init__(self, email: str):
        self.email = email
        self.breaker = CircuitBreaker(threshold=3, reset_timeout=600.0)

    def record_success(self):
        self.breaker.record_success()

    def record_failure(self):
        self.breaker.record_failure()

    def trip(self):
        self.breaker.trip()

    @property
    def is_healthy(self) -> bool:
        return not self.breaker.is_open


# ---------------------------------------------------------------------------
# EnrichmentRoute ABC
# ---------------------------------------------------------------------------

class EnrichmentRoute(ABC):
    name: str = "base"

    @abstractmethod
    def enrich_one(self, contact: Dict) -> Optional[Dict]:
        """Enrich a single contact. Returns dict of enriched fields or None on failure."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this route can currently accept requests."""
        ...

    @property
    def remaining_today(self) -> int:
        return 999  # override in subclasses with quotas


# ---------------------------------------------------------------------------
# SnippetOnlyRoute — trivial passthrough, always succeeds
# ---------------------------------------------------------------------------

class SnippetOnlyRoute(EnrichmentRoute):
    name = "snippet_only"

    def enrich_one(self, contact: Dict) -> Optional[Dict]:
        return {}  # empty enrichment — caller merges nothing new

    def is_available(self) -> bool:
        return True


# ---------------------------------------------------------------------------
# EnrichmentRouter
# ---------------------------------------------------------------------------

_EXTRACT_WAIT = re.compile(r'[Ww]ait\s+(\d+)\s+seconds?')


def _extract_linkedin_username(url: str) -> Optional[str]:
    match = re.search(r'linkedin\.com/in/([^/?#]+)', url)
    if match:
        return match.group(1).rstrip('/')
    return None


class EnrichmentRouter:
    """Distributes enrichment requests across multiple routes with fallback.

    Usage (drop-in replacement for LinkedInEnricher):
        router = EnrichmentRouter()
        contacts = router.enrich_contacts(contacts)
    """

    def __init__(self, routes: Optional[List[EnrichmentRoute]] = None):
        if routes is not None:
            self._routes = routes
        else:
            self._routes = self._auto_configure_routes()
        self._snippet_only = SnippetOnlyRoute()
        self._round_robin_idx = -1
        # Stats for summary
        self._stats: Dict[str, Dict] = {}
        for r in self._routes:
            self._stats[r.name] = {"success": 0, "fail": 0}
        self._stats["snippet_only"] = {"success": 0, "fail": 0}

    def _auto_configure_routes(self) -> List[EnrichmentRoute]:
        from apify_enricher import ApifyProfileRoute
        from brightdata_enricher import BrightDataEnrichmentRoute

        self._apify_route = ApifyProfileRoute()
        self._brightdata_route = BrightDataEnrichmentRoute()
        routes: List[EnrichmentRoute] = []  # legacy list; empty unless ENABLE_LEGACY_ROUTES=true

        if os.getenv("ENABLE_LEGACY_ROUTES", "false").lower() == "true":
            # Bright Data MCP route (parallel — same token, richer data potential)
            if os.getenv("BRIGHTDATA_API_TOKEN"):
                try:
                    from brightdata_mcp_enricher import BrightDataMCPEnrichmentRoute
                    routes.append(BrightDataMCPEnrichmentRoute())
                    print("   [EnrichmentRouter] BrightData MCP route enabled.")
                except ImportError:
                    print("   [EnrichmentRouter] brightdata_mcp_enricher not available, skipping.")

            # MCP route (requires LinkedIn account + MCP server)
            if is_route_enabled("linkedin_mcp"):
                try:
                    from linkedin_enricher import MCPEnrichmentRoute
                    routes.append(MCPEnrichmentRoute())
                except ImportError:
                    print("   [EnrichmentRouter] linkedin_enricher not available, skipping.")

            # Voyager route (requires LINKEDIN_EMAIL)
            if os.getenv("LINKEDIN_EMAIL"):
                try:
                    from voyager_enricher import VoyagerEnrichmentRoute
                    routes.append(VoyagerEnrichmentRoute())
                except ImportError:
                    print("   [EnrichmentRouter] voyager_enricher not available, skipping.")

            # Paid API route (requires PAID_ENRICHMENT_API_KEY)
            if os.getenv("PAID_ENRICHMENT_API_KEY"):
                try:
                    from paid_api_enricher import PaidAPIEnrichmentRoute
                    routes.append(PaidAPIEnrichmentRoute())
                except ImportError:
                    print("   [EnrichmentRouter] paid_api_enricher not available, skipping.")

        return routes

    def _select_primary_route(self, contact: Dict) -> Optional[EnrichmentRoute]:
        """Pick the best available route using weighted round-robin."""
        available = [r for r in self._routes if r.is_available()]
        if not available:
            return None

        # High-value personas: try most reliable route first (index 0)
        if contact.get("persona") in ("bc_alumni", "hiring_manager"):
            return available[0]

        # Round-robin among available routes weighted by remaining quota
        self._round_robin_idx = (self._round_robin_idx + 1) % len(available)
        return available[self._round_robin_idx]

    def _enrich_with_fallback(self, contact: Dict) -> Tuple[Optional[Dict], str]:
        """Try routes in order until one succeeds. Returns (result, route_name)."""
        primary = self._select_primary_route(contact)
        if primary is None:
            return {}, "snippet_only"

        # Build ordered fallback list: primary first, then others, then snippet
        ordered: List[EnrichmentRoute] = [primary]
        for r in self._routes:
            if r is not primary and r.is_available():
                ordered.append(r)

        for route in ordered:
            if not route.is_available():
                continue
            result = route.enrich_one(contact)
            if result is not None:
                return result, route.name
            # failure already recorded inside enrich_one

        return {}, "snippet_only"

    def _enrich_split(self, contact: Dict, *, target_company: str, target_slug: str,
                      company_url: str) -> Tuple[Optional[Dict], str]:
        """Split enrichment: apify profile (required) + brightdata posts (optional)."""
        from enrichment_gates import (
            gate_company_match,
            gate_bc_alumni,
            gate_hm_seniority,
            detect_active_hiring_signal,
        )

        profile = self._apify_route.enrich_one(contact)
        if not profile:
            return None, "apify_failed"

        merged = dict(profile)
        merged["_filtered_out"] = False

        # Gate A — company match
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

        # Gate B — BC alumni (only for bc_alumni persona)
        if contact.get("persona") == "bc_alumni":
            result_b = gate_bc_alumni(profile)
            if not result_b["passed"]:
                merged["_filtered_out"] = True
                merged["_filter_reason"] = result_b["reason"]
                return merged, "apify_only_filtered"

        # Gate C — HM seniority (only for hiring_manager persona)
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

        print(f"   [split] {contact.get('name', '?')}: posts={len(merged['post_items'])}, "
              f"about={len(merged.get('about') or '')} chars, "
              f"headline={len(merged.get('headline') or '')} chars")

        # Step 4: Active-hiring signal detection (pure, cheap).
        signal = detect_active_hiring_signal(merged)
        merged["active_hiring_signal"] = signal is not None
        merged["hiring_signal_post"] = signal or {}

        return merged, "split"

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
            contact["active_hiring_signal"] = result.get("active_hiring_signal", False)
            contact["hiring_signal_post"] = result.get("hiring_signal_post", {})
            contact["_enriched"] = True
            contact["_enriched_by"] = used_route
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

    def _print_summary(self, total: int, enriched: int):
        print(f"\n   [Enrichment Router] Summary:")
        for route_name, s in self._stats.items():
            if s["success"] > 0 or s["fail"] > 0:
                # Find circuit breaker state for this route
                state = ""
                for r in self._routes:
                    if r.name == route_name:
                        cb = getattr(r, "_circuit_breaker", None)
                        if cb:
                            state = f" (circuit: {cb.state.upper()})"
                        break
                label = route_name.replace("_", " ")
                print(f"     {label:<16} {s['success']} succeeded{state}")
        pct = (enriched / total * 100) if total else 0
        print(f"     Total: {enriched}/{total} enriched ({pct:.0f}%)\n")
        pct = (enriched / total * 100) if total else 0
        print(f"     Total: {enriched}/{total} enriched ({pct:.0f}%)\n")
