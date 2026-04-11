import os
from dotenv import load_dotenv


load_dotenv()


ROUTES = {
    "tavily": {
        "stage": "discovery",
        "toggle": "ENABLE_TAVILY",
        "credential": "TAVILY_API_KEY",
        "label": "tavily",
    },
    "vertex_ai": {
        "stage": "discovery",
        "toggle": "ENABLE_VERTEX_AI",
        "credential": "VERTEX_API_KEY",
        "label": "vertex_ai",
    },
    "google_cse": {
        "stage": "discovery",
        "toggle": "ENABLE_GOOGLE_CSE",
        "credential": "GOOGLE_SEARCH_API_KEY",
        "label": "google_cse",
    },
    "linkedin_mcp_discovery": {
        "stage": "discovery",
        "toggle": "ENABLE_LINKEDIN_MCP_DISCOVERY",
        "credential": None,
        "label": "linkedin_mcp_discovery",
    },
    "brightdata_rest": {
        "stage": "enrichment",
        "toggle": "ENABLE_BRIGHTDATA_REST",
        "credential": "BRIGHTDATA_API_TOKEN",
        "label": "brightdata_rest",
    },
    "linkedin_mcp": {
        "stage": "enrichment",
        "toggle": "ENABLE_LINKEDIN_MCP",
        "credential": None,
        "label": "linkedin_mcp",
    },
    "voyager": {
        "stage": "enrichment",
        "toggle": "ENABLE_VOYAGER",
        "credential": "LINKEDIN_EMAIL",
        "label": "voyager",
    },
    "paid_api": {
        "stage": "enrichment",
        "toggle": "ENABLE_PAID_API",
        "credential": "PAID_ENRICHMENT_API_KEY",
        "label": "paid_api",
    },
    "pre_email_research": {
        "stage": "research",
        "toggle": "ENABLE_PRE_EMAIL_RESEARCH",
        "credential": "TAVILY_API_KEY",
        "label": "pre_email_research",
    },
}


def _parse_bool(value: str):
    lowered = value.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    return None


def _credential_present(credential_name: str | None) -> bool:
    if credential_name is None:
        return True
    return bool(os.getenv(credential_name, "").strip())


def is_route_enabled(name: str) -> bool:
    route = ROUTES[name]
    toggle_name = route["toggle"]
    toggle_value = os.getenv(toggle_name)
    credential_name = route["credential"]

    if toggle_value is not None:
        enabled = _parse_bool(toggle_value)
        if enabled is None:
            return False
        if not enabled:
            return False
        if credential_name is None:
            return True
        if not _credential_present(credential_name):
            print(f"[Route Config] {name} enabled but missing {credential_name}; skipping.")
            return False
        return True

    if credential_name is None:
        return False
    return _credential_present(credential_name)


def get_enabled_routes(stage: str) -> list[str]:
    return [
        name
        for name, route in ROUTES.items()
        if route["stage"] == stage and is_route_enabled(name)
    ]


def print_startup_summary() -> None:
    stages = [
        ("discovery", "Stage 1 — Discovery"),
        ("enrichment", "Stage 1.5 — Enrichment"),
        ("research", "Stage 3 — Pre-email Research"),
    ]
    for stage_name, header in stages:
        print(f"[Route Config] {header}")
        for name, route in ROUTES.items():
            if route["stage"] != stage_name:
                continue
            status = "ON" if is_route_enabled(name) else "OFF"
            print(f"  {route['label']:<24} {status}")
