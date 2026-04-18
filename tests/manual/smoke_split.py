"""Manual smoke test — requires live API credentials. Not run in CI.

Usage: ensure APIFY_API_TOKEN and BRIGHTDATA_API_TOKEN are in .env, then:
    python tests/manual/smoke_split.py
"""
import os, json
from dotenv import load_dotenv
load_dotenv()
from enrichment_router import EnrichmentRouter

URLS = [
    ("https://www.linkedin.com/in/alexis-caesar/", "Bland", "bland-ai"),
    ("https://www.linkedin.com/in/tarahabibi/", "Bland", "bland-ai"),
    ("https://www.linkedin.com/in/andrealanfranconi/", "Bland", "bland-ai"),
]

router = EnrichmentRouter()
for url, company, slug in URLS:
    print(f"\n=== {url} ===")
    contacts = [{"linkedin_url": url, "persona": "hiring_manager"}]
    out = router.enrich_contacts(contacts, target_company=company, target_slug=slug,
                                  company_url=f"https://www.linkedin.com/company/{slug}/")
    c = out[0]
    print(json.dumps({
        "enriched": c.get("_enriched"),
        "route": c.get("_enriched_by"),
        "headline": c.get("headline"),
        "about_len": len(c.get("about") or ""),
        "company_slug": c.get("current_company_slug"),
        "seniority_signals": c.get("seniority_signals"),
        "demoted_from": c.get("_demoted_from"),
        "posts": len(c.get("post_items") or []),
        "filtered_out": c.get("_filtered_out"),
    }, indent=2))
