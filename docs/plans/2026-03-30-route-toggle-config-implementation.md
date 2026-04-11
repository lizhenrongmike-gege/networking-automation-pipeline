# Route Toggle Configuration Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add explicit route toggles for discovery and enrichment so the pipeline can safely enable, disable, and combine fallback routes without code changes.

**Architecture:** Introduce a small `route_config.py` module that resolves `ENABLE_*` environment flags with credential-aware auto-detection. Wire discovery and enrichment route selection through this shared module, then surface the active route matrix at batch startup.

**Tech Stack:** Python, dotenv/env vars, existing discovery/enrichment router modules, pytest

---

### Task 1: Add route config unit tests

**Files:**
- Create: `tests/test_route_config.py`
- Test: `tests/test_route_config.py`

**Step 1: Write the failing test**

Add tests that verify:
- explicit `ENABLE_* = true` enables a route when credentials are present
- explicit `ENABLE_* = false` disables a route even when credentials are present
- unset toggle falls back to credential auto-detection
- credential-less routes like LinkedIn MCP discovery are opt-in only
- `get_enabled_routes(stage)` returns only enabled route names

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_route_config.py -q`
Expected: FAIL because `route_config.py` does not exist yet.

**Step 3: Write minimal implementation**

Create `route_config.py` with:
- route registry metadata
- `is_route_enabled(name)`
- `get_enabled_routes(stage)`
- `print_startup_summary()`

**Step 4: Run test to verify it passes**

Run: `pytest tests/test_route_config.py -q`
Expected: PASS

### Task 2: Wire discovery through route config

**Files:**
- Modify: `discovery_api.py`
- Test: `tests/test_discovery_route_config.py`

**Step 1: Write the failing test**

Add tests that verify `_discover_employees()`:
- uses only enabled discovery routes
- does not call disabled routes
- preserves fallback order among enabled routes

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_discovery_route_config.py -q`
Expected: FAIL because discovery still reads `CONTACT_DISCOVERY_METHOD`.

**Step 3: Write minimal implementation**

Update `discovery_api.py` to:
- import `is_route_enabled`
- remove `CONTACT_DISCOVERY_METHOD` routing logic
- try discovery providers only when enabled
- keep broad-search MCP path behind the same toggle rules

**Step 4: Run test to verify it passes**

Run: `pytest tests/test_discovery_route_config.py -q`
Expected: PASS

### Task 3: Wire enrichment router through route config

**Files:**
- Modify: `enrichment_router.py`
- Test: `tests/test_enrichment_route_config.py`

**Step 1: Write the failing test**

Add tests that verify `_auto_configure_routes()` only instantiates enabled enrichment routes.

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_enrichment_route_config.py -q`
Expected: FAIL because enrichment still auto-detects solely from credentials.

**Step 3: Write minimal implementation**

Update `enrichment_router.py` to gate Bright Data, MCP, Voyager, and paid routes with `is_route_enabled()`.

**Step 4: Run test to verify it passes**

Run: `pytest tests/test_enrichment_route_config.py -q`
Expected: PASS

### Task 4: Surface active route summary in batch startup

**Files:**
- Modify: `main.py`
- Test: `tests/test_main_route_summary.py`

**Step 1: Write the failing test**

Add a test that verifies `process_batch()` prints the startup route summary before processing jobs.

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_main_route_summary.py -q`
Expected: FAIL because no summary is printed today.

**Step 3: Write minimal implementation**

Update `main.py` to call `print_startup_summary()` near the top of `process_batch()`.

**Step 4: Run test to verify it passes**

Run: `pytest tests/test_main_route_summary.py -q`
Expected: PASS

### Task 5: Verification

**Files:**
- Modify: `.env` if needed for local toggle examples only

**Step 1: Run focused tests**

Run: `pytest tests/test_route_config.py tests/test_discovery_route_config.py tests/test_enrichment_route_config.py tests/test_main_route_summary.py -q`
Expected: PASS

**Step 2: Run one broader smoke test**

Run: `pytest tests/test_target_jobs.py -q`
Expected: PASS or skip without route-selection regressions.
