"""Stage 1.5: LinkedIn Profile Enrichment via MCP Server (Patchright).

Uses stickerdaniel/linkedin-mcp-server with Patchright Chromium (undetected).
Now implements the EnrichmentRoute interface so EnrichmentRouter can use it
as one of several routes with circuit breaking and daily quotas.

Anti-ban measures applied here:
- 8s base delay with ±40% jitter (was 2.0s fixed — the cause of the ban)
- Hourly cap: 25 profiles/hour
- Daily cap: 80 profiles/day (persisted to disk)
- Parses "Wait N seconds" from MCP ToolError and honours it
- Circuit breaker trips immediately on auth/checkpoint errors
- Shares AccountHealthTracker with VoyagerEnrichmentRoute (same credentials)
"""

import asyncio
import json
import os
import re
import sys
from typing import Dict, List, Optional

from dotenv import load_dotenv
from openai import OpenAI

from enrichment_router import (
    AccountHealthTracker,
    CircuitBreaker,
    DailyQuota,
    EnrichmentRoute,
    SafeRateLimiter,
    _extract_linkedin_username,
)

load_dotenv()

_WAIT_RE = re.compile(r'[Ww]ait\s+(\d+)\s+seconds?')


class MCPEnrichmentRoute(EnrichmentRoute):
    """Fetch full LinkedIn profiles via the stickerdaniel MCP server (Patchright)."""

    name = "mcp"

    def __init__(self):
        self._email = os.getenv("LINKEDIN_EMAIL", "")
        self._account_health = AccountHealthTracker.for_account(self._email)
        self._circuit_breaker = CircuitBreaker(threshold=3, reset_timeout=300.0)
        self._quota = DailyQuota("mcp", daily_limit=80)
        self._rate_limiter = SafeRateLimiter(base_delay=8.0, jitter_pct=0.4,
                                             hourly_cap=25, daily_cap=80)
        self._cache: Dict[str, Dict] = {}
        self._openai = OpenAI()

    def _llm_parse_profile(self, raw_text: str, username: str) -> Optional[Dict]:
        """Use gpt-4o-mini to parse raw scraped text into structured dict."""
        prompt = f"""
You are an expert resume parser. I will provide raw text scraped from a LinkedIn profile.
Extract the following information and output ONLY valid JSON.
Fields:
- "full_name": string or ""
- "first_name": string or ""
- "last_name": string or ""
- "headline": string or ""
- "current_title": string or ""
- "current_company": string or ""
- "location": string or ""
- "schools": array of strings (names of universities/colleges attended)
- "is_boston_college_alum": boolean (true if they attended Boston College or BC)
- "experience_summary": an abbreviated string containing the roles and companies, up to 100 words.

Raw Profile Text:
{raw_text[:8000]}
"""
        try:
            response = self._openai.chat.completions.create(
                model="gpt-4o-mini",
                temperature=0.0,
                response_format={"type": "json_object"},
                messages=[{"role": "system", "content": prompt}]
            )
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            print(f"   [MCP] LLM parsing error for {username}: {e}")
            return None

    async def _fetch_profile_async(self, session, username: str) -> Optional[str]:
        """Fetch raw profile text via MCP tool call, with rate-limit parsing."""
        from mcp.client.session import ClientSession  # noqa: F401

        for attempt in range(12):
            try:
                result = await session.call_tool(
                    "get_person_profile",
                    arguments={"linkedin_username": username, "sections": "experience,education"}
                )
                if getattr(result, "isError", False):
                    err = "".join([getattr(c, "text", str(c)) for c in result.content])

                    # MCP server reported rate limit — honour suggested wait time
                    wait_match = _WAIT_RE.search(err)
                    if wait_match or "rate limit" in err.lower():
                        wait = int(wait_match.group(1)) if wait_match else 300
                        print(f"   [MCP] Rate limit for {username}. Waiting {wait}s.")
                        self._circuit_breaker.record_failure()
                        self._account_health.record_failure()
                        await asyncio.sleep(wait)
                        return None

                    # Auth/checkpoint — trip breaker immediately
                    if any(kw in err.lower() for kw in ("checkpoint", "authentication", "login")):
                        print(f"   [MCP] Auth issue for {username}: {err[:80]}")
                        self._circuit_breaker.trip()
                        self._account_health.trip()
                        return None

                    # Browser setup still in progress — wait and retry
                    if "background" in err.lower() or "setup" in err.lower():
                        print(f"   [MCP] Setup in progress (attempt {attempt+1}/12)...")
                        await asyncio.sleep(10)
                        continue

                    print(f"   [MCP] Tool error for {username}: {err[:80]}")
                    return None

                raw = "\n".join([getattr(c, "text", str(c)) for c in result.content])
                return raw

            except Exception as e:
                err = str(e)
                if "background" in err.lower() or "setup" in err.lower():
                    await asyncio.sleep(10)
                    continue
                print(f"   [MCP] Exception for {username}: {err[:80]}")
                return None

        return None

    async def _async_enrich_one(self, contact: Dict) -> Optional[Dict]:
        from mcp.client.stdio import stdio_client, StdioServerParameters

        url = contact.get("linkedin_url", "")
        username = _extract_linkedin_username(url)
        if not username:
            return None

        if username in self._cache:
            return self._cache[username]

        env = os.environ.copy()
        env["PLAYWRIGHT_BROWSERS_PATH"] = "/Users/lizhenrong/.linkedin-mcp/patchright-browsers"
        server_params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "linkedin_mcp_server"],
            env=env,
        )

        try:
            async with stdio_client(server_params) as (read, write):
                from mcp.client.session import ClientSession
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    raw = await self._fetch_profile_async(session, username)
        except Exception as e:
            print(f"   [MCP] Session error: {e}")
            self._circuit_breaker.record_failure()
            return None

        if not raw:
            self._circuit_breaker.record_failure()
            return None

        parsed = self._llm_parse_profile(raw, username)
        if parsed:
            self._cache[username] = parsed
            self._circuit_breaker.record_success()
            self._account_health.record_success()
            self._quota.record_use()
            self._rate_limiter.record_use()
            delay = self._rate_limiter.next_delay()
            await asyncio.sleep(delay)
        return parsed

    def enrich_one(self, contact: Dict) -> Optional[Dict]:
        """Synchronous wrapper — starts its own event loop per call."""
        if not self.is_available():
            return None
        return asyncio.run(self._async_enrich_one(contact))

    def is_available(self) -> bool:
        return (
            not self._circuit_breaker.is_open and
            not self._account_health.breaker.is_open and
            self._quota.can_use() and
            self._rate_limiter.can_proceed()
        )

    @property
    def remaining_today(self) -> int:
        return self._quota.remaining


# ---------------------------------------------------------------------------
# Backward-compatible alias
# LinkedInEnricher is kept so any code still importing it doesn't break.
# ---------------------------------------------------------------------------

class LinkedInEnricher:
    """Backward-compatible wrapper — delegates to EnrichmentRouter internally."""

    def __init__(self, rate_limit_seconds: float = 8.0):
        # rate_limit_seconds is ignored; EnrichmentRouter manages its own pacing.
        # Kept in signature for call-site compatibility.
        from enrichment_router import EnrichmentRouter
        self._router = EnrichmentRouter()

    def enrich_contacts(self, contacts: List[Dict]) -> List[Dict]:
        return self._router.enrich_contacts(contacts)
