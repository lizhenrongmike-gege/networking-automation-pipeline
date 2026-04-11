# Route Toggle Configuration System

**Date:** 2026-03-30
**Status:** Approved design

## Problem

Discovery (Stage 1) and enrichment (Stage 1.5) routes are controlled by a mix of implicit credential detection and the `CONTACT_DISCOVERY_METHOD` env var. There is no single place to explicitly enable or disable individual services. The user wants a simple toggle for every route.

## Design Decisions

- **Config location:** Extend existing `.env` file with `ENABLE_*` boolean toggles.
- **Missing credentials:** Warn and skip (print a warning, return `False`).
- **Replaces:** `CONTACT_DISCOVERY_METHOD` env var is removed entirely.
- **Backward compatible:** If no `ENABLE_*` toggle is set for a route, fall back to auto-detection (credential exists = enabled).

## `.env` Additions

```env
# ── Route Toggles ──────────────────────────
# Stage 1: Discovery
ENABLE_TAVILY=true
ENABLE_VERTEX_AI=true
ENABLE_GOOGLE_CSE=false
ENABLE_LINKEDIN_MCP_DISCOVERY=false

# Stage 1.5: Enrichment
ENABLE_BRIGHTDATA_REST=true
ENABLE_VOYAGER=false
ENABLE_PAID_API=false

# Stage 3: Pre-email Research
ENABLE_PRE_EMAIL_RESEARCH=true
```

**Semantics:**
- `true` = enabled (credential still required; warn + skip if missing)
- `false` = disabled (route skipped regardless of credentials)
- Not set = auto-detect (enabled if credential env var is non-empty)

## New File: `route_config.py`

~60 lines. Central toggle logic.

### Route Registry

```python
ROUTES = {
    # name                     stage          required credential env var
    "tavily":                  {"stage": "discovery",   "credential": "TAVILY_API_KEY"},
    "vertex_ai":               {"stage": "discovery",   "credential": "VERTEX_API_KEY"},
    "google_cse":              {"stage": "discovery",   "credential": "GOOGLE_CSE_API_KEY"},
    "linkedin_mcp_discovery":  {"stage": "discovery",   "credential": None},

    "brightdata_rest":         {"stage": "enrichment",  "credential": "BRIGHTDATA_API_TOKEN"},
    "voyager":                 {"stage": "enrichment",  "credential": "LINKEDIN_EMAIL"},
    "paid_api":                {"stage": "enrichment",  "credential": "PAID_ENRICHMENT_API_KEY"},

    "pre_email_research":      {"stage": "research",    "credential": "TAVILY_API_KEY"},
}
```

### Public API

```python
def is_route_enabled(name: str) -> bool:
    """Check if a route is enabled.

    Resolution order:
      1. ENABLE_{NAME} env var set to 'true'/'false' → use that
         (but if 'true' and credential is missing → warn, return False)
      2. ENABLE_{NAME} not set → auto-detect (credential env var is non-empty)
    """

def get_enabled_routes(stage: str) -> list[str]:
    """Return names of all enabled routes for a given stage."""

def print_startup_summary() -> None:
    """Print a table of all routes with ON/OFF status and reason.

    Example output:
      [Route Config] Stage 1 — Discovery
        tavily              ON
        vertex_ai           ON
        google_cse          OFF (disabled)
        linkedin_mcp        OFF (disabled)
      [Route Config] Stage 1.5 — Enrichment
        brightdata_rest     ON
        voyager             OFF (disabled)
        paid_api            OFF (no PAID_ENRICHMENT_API_KEY)
      [Route Config] Stage 3 — Pre-email Research
        pre_email_research  ON
    """
```

### Toggle Resolution Logic

```
toggle_value = os.getenv(f"ENABLE_{name.upper()}")

if toggle_value is not None:
    if toggle_value.lower() == "true":
        if credential required and credential missing:
            print warning → return False
        return True
    else:
        return False
else:
    # Auto-detect: enabled if credential exists
    if no credential required:
        return False  (opt-in only for credential-less routes like linkedin_mcp)
    return bool(os.getenv(credential))
```

## Changes to Existing Files

### `enrichment_router.py` — `_auto_configure_routes()`

**Before (lines 286-323):**
```python
if os.getenv("BRIGHTDATA_API_TOKEN"):
    from brightdata_enricher import BrightDataEnrichmentRoute
    routes.append(BrightDataEnrichmentRoute())
```

**After:**
```python
from route_config import is_route_enabled

if is_route_enabled("brightdata_rest"):
    from brightdata_enricher import BrightDataEnrichmentRoute
    routes.append(BrightDataEnrichmentRoute())
```

Same pattern for voyager and paid_api routes.

### `discovery_api.py` — `_discover_employees()`

**Before (line 622+):**
```python
method = os.getenv("CONTACT_DISCOVERY_METHOD", "vertex+tavily")
if "tavily" in method:
    results += self._search_tavily(...)
if "vertex" in method:
    results += self._search_vertex_ai(...)
```

**After:**
```python
from route_config import is_route_enabled

results = []
if is_route_enabled("tavily"):
    results += self._search_tavily(...)
if is_route_enabled("vertex_ai"):
    results += self._search_vertex_ai(...)
if is_route_enabled("google_cse"):
    results += self._search_google_cse(...)
```

### `main.py` — `process_batch()`

- Call `print_startup_summary()` at the top of `process_batch()` before processing any rows.
- Gate the pre-email research step:
  ```python
  if is_route_enabled("pre_email_research"):
      research_brief = researcher.research_recipient(...)
  else:
      research_brief = {}
  ```

### `.env`

- Remove: `CONTACT_DISCOVERY_METHOD=vertex+tavily`
- Add: the toggle block from the "`.env` Additions" section above.

## Files Changed

| File | Action | What |
|------|--------|------|
| `route_config.py` | **CREATE** | Central toggle reader (~60 lines) |
| `.env` | **EDIT** | Remove `CONTACT_DISCOVERY_METHOD`, add `ENABLE_*` toggles |
| `enrichment_router.py` | **EDIT** | Replace credential checks with `is_route_enabled()` |
| `discovery_api.py` | **EDIT** | Replace `CONTACT_DISCOVERY_METHOD` with `is_route_enabled()` |
| `main.py` | **EDIT** | Add startup summary, gate pre-email research |

## Not Changed

- `brightdata_enricher.py` — no changes needed (instantiation gated by router)
- `voyager_enricher.py` — same
- `email_generator.py` — not affected
- `pre_email_research.py` — not affected (gated by caller in main.py)
