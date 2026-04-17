from unittest.mock import patch, MagicMock
from enrichment_router import EnrichmentRouter


def _router_with_mocks(profile_result, posts_result):
    router = EnrichmentRouter.__new__(EnrichmentRouter)
    router._apify_route = MagicMock()
    router._apify_route.enrich_one.return_value = profile_result
    router._brightdata_route = MagicMock()
    router._brightdata_route.fetch_posts.return_value = posts_result
    router._routes = []
    router._snippet_only = None
    router._round_robin_idx = -1
    router._stats = {"apify_profile": {"success": 0, "fail": 0}, "brightdata": {"success": 0, "fail": 0}, "snippet_only": {"success": 0, "fail": 0}}
    return router


def test_enrich_split_happy_path():
    profile = {
        "full_name": "Alexis Caesar",
        "current_company": "Bland",
        "current_company_slug": "bland-ai",
        "experience": [{"company_slug": "bland-ai", "end_date": None, "company": "Bland", "title": "Head of GTM"}],
        "education": [],
    }
    posts = {"post_items": [{"title": "hi"}], "recent_activity": "hi"}
    router = _router_with_mocks(profile, posts)
    contact = {"linkedin_url": "https://www.linkedin.com/in/alexis-caesar/", "persona": "hiring_manager"}
    with patch.dict("os.environ", {"ENABLE_POSTS_ENRICHMENT": "true"}):
        merged, route_name = router._enrich_split(contact, target_company="Bland", target_slug="bland-ai", company_url="")
    assert route_name == "split"
    assert merged["_filtered_out"] is False
    # HM with no seniority keyword in sparse profile → demoted
    assert merged.get("persona") == "senior_ic" or merged.get("_demoted_from") == "hiring_manager"
    assert merged["recent_activity"] == "hi"


def test_enrich_split_profile_fail_returns_none():
    router = _router_with_mocks(None, None)
    contact = {"linkedin_url": "https://www.linkedin.com/in/x/"}
    merged, route_name = router._enrich_split(contact, target_company="X", target_slug="x", company_url="")
    assert merged is None
    assert route_name == "apify_failed"


def test_enrich_split_company_mismatch_filters_out():
    profile = {
        "full_name": "A B",
        "current_company": "Other",
        "current_company_slug": "other-co",
        "experience": [],
        "education": [],
    }
    router = _router_with_mocks(profile, None)
    contact = {"linkedin_url": "https://www.linkedin.com/in/a/", "persona": "hiring_manager"}
    merged, route_name = router._enrich_split(contact, target_company="Bland", target_slug="bland-ai", company_url="")
    assert merged["_filtered_out"] is True
    assert route_name == "apify_only_filtered"
    # posts call skipped
    router._brightdata_route.fetch_posts.assert_not_called()


def test_enrich_split_posts_disabled():
    profile = {
        "full_name": "A B",
        "current_company": "Bland",
        "current_company_slug": "bland-ai",
        "experience": [],
        "education": [],
        "headline": "Director of GTM",
    }
    router = _router_with_mocks(profile, None)
    contact = {"linkedin_url": "https://www.linkedin.com/in/a/", "persona": "hiring_manager"}
    with patch.dict("os.environ", {"ENABLE_POSTS_ENRICHMENT": "false"}):
        merged, route_name = router._enrich_split(contact, target_company="Bland", target_slug="bland-ai", company_url="")
    assert merged["recent_activity"] == ""
    router._brightdata_route.fetch_posts.assert_not_called()
