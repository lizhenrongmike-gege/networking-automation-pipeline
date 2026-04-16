import pytest
from unittest.mock import patch, MagicMock
from jd_parser import JobDescriptionData


def test_jd_data_has_team_fields():
    """New team extraction fields exist on the model with defaults."""
    data = JobDescriptionData(
        company_name="Klarity",
        role_title="GTM Engineer",
        approximate_team_name="GTM",
        core_skills=["Salesforce"],
        seniority="Mid",
        domain_keywords=["revenue operations"],
        strategic_goal="build revenue OS",
        implicit_challenge="scaling GTM infra",
        niche_tech_stack=["Clay"],
        cross_functional_teams=["Sales"],
        location="San Francisco, CA",
        is_remote=False,
        team_keyword="GTM",
        team_keyword_2="Go-to-Market",
        has_abbreviation=True,
        role_inferred_team="GTM",
    )
    assert data.team_keyword == "GTM"
    assert data.team_keyword_2 == "Go-to-Market"
    assert data.has_abbreviation is True
    assert data.role_inferred_team == "GTM"


from discovery_api import _normalize_linkedin_url, _build_hm_queries, ContactDiscoverer


def test_normalize_linkedin_url_strips_trailing_slash():
    assert _normalize_linkedin_url("https://www.linkedin.com/in/benkanellitsas/") == "https://www.linkedin.com/in/benkanellitsas"


def test_normalize_linkedin_url_strips_locale_prefix():
    assert _normalize_linkedin_url("https://uk.linkedin.com/in/dilara-bahceci-1301/tr") == "https://www.linkedin.com/in/dilara-bahceci-1301"


def test_normalize_linkedin_url_strips_query_params():
    assert _normalize_linkedin_url("https://www.linkedin.com/in/johndoe?trk=public_profile") == "https://www.linkedin.com/in/johndoe"


def test_normalize_linkedin_url_passthrough():
    assert _normalize_linkedin_url("https://www.linkedin.com/in/benkanellitsas") == "https://www.linkedin.com/in/benkanellitsas"


def test_build_hm_queries_with_abbreviation():
    queries = _build_hm_queries(
        team_keyword="GTM",
        team_keyword_2="Go-to-Market",
        has_abbreviation=True,
        role_inferred_team="GTM",
        company_name="Klarity",
        company_domain="klarityai",
        location="San Francisco",
    )
    assert "tavily_r1" in queries
    assert "vertex_r1" in queries
    assert "GTM" in queries["tavily_r1"]
    assert '"klarityai"' in queries["tavily_r1"]
    assert "San Francisco" in queries["tavily_r1"]
    assert "Director OR VP OR Head OR Lead OR Manager OR Officer OR Senior OR Specialist" in queries["tavily_r1"]
    assert "Director OR VP OR Head OR Lead" in queries["vertex_r1"]
    assert "Klarity" in queries["vertex_r1"]
    assert "tavily_r2" in queries
    assert "vertex_r2" in queries
    assert '"Go-to-Market"' in queries["tavily_r2"]
    assert "vertex_r3" in queries
    assert "GTM" in queries["vertex_r3"]


def test_build_hm_queries_multiword_no_abbreviation():
    queries = _build_hm_queries(
        team_keyword="Customer Support",
        team_keyword_2="Customer Support",
        has_abbreviation=False,
        role_inferred_team="Customer Support",
        company_name="Acme",
        company_domain="acme-inc",
        location="New York",
    )
    assert '"Customer Support"' in queries["tavily_r1"]
    assert "Customer Support" in queries["tavily_r2"]
    assert '"Customer Support"' not in queries["tavily_r2"]


@patch("discovery_api.requests.post")
@patch("discovery_api.TAVILY_API_KEY", "fake-key")
@patch("discovery_api.OPENAI_API_KEY", None)
def test_search_tavily_hm_returns_parsed_results(mock_post):
    mock_post.return_value = MagicMock(
        status_code=200,
        json=lambda: {
            "results": [
                {
                    "title": "Ben Kanellitsas - Klarity - LinkedIn",
                    "url": "https://www.linkedin.com/in/benkanellitsas",
                    "content": "Director of GTM Ops at Klarity",
                    "raw_content": "Director of GTM Ops at Klarity, San Francisco",
                },
            ]
        },
    )
    mock_post.return_value.raise_for_status = lambda: None

    discoverer = ContactDiscoverer()
    query = 'site:linkedin.com/in/ GTM (Director OR VP OR Head OR Lead OR Manager OR Officer OR Senior OR Specialist) "klarityai" OR "Klarity" "San Francisco"'
    results = discoverer._search_tavily_hm(query, company="Klarity", keyword="GTM", max_results=15)

    assert len(results) == 1
    assert results[0]["name"] == "Ben Kanellitsas"
    assert results[0]["linkedin_url"] == "https://www.linkedin.com/in/benkanellitsas"
    assert results[0]["company"] == "Klarity"


@patch("discovery_api.requests.post")
@patch("discovery_api.VERTEX_API_KEY", "fake-key")
@patch("discovery_api.VERTEX_PROJECT_ID", "test-project")
@patch("discovery_api.VERTEX_ENGINE_ID", "test-engine")
@patch("discovery_api.OPENAI_API_KEY", None)
def test_search_vertex_ai_hm_returns_parsed_results(mock_post):
    mock_post.return_value = MagicMock(
        status_code=200,
        json=lambda: {
            "results": [
                {
                    "document": {
                        "derivedStructData": {
                            "link": "https://www.linkedin.com/in/benkanellitsas",
                            "title": "Ben Kanellitsas - Klarity - LinkedIn",
                            "snippets": [{"snippet": "Director of GTM Ops at Klarity"}],
                            "pagemap": {
                                "metatags": [{
                                    "profile:first_name": "Ben",
                                    "profile:last_name": "Kanellitsas",
                                    "og:title": "Ben Kanellitsas",
                                    "og:description": "Director of GTM Ops at Klarity",
                                }]
                            },
                        }
                    }
                }
            ]
        },
    )
    mock_post.return_value.raise_for_status = lambda: None

    discoverer = ContactDiscoverer()
    query = 'GTM Klarity San Francisco (Director OR VP OR Head OR Lead)'
    results = discoverer._search_vertex_ai_hm(query, company="Klarity", keyword="GTM", max_results=15)

    assert len(results) == 1
    assert results[0]["name"] == "Ben Kanellitsas"
    assert results[0]["linkedin_url"] == "https://www.linkedin.com/in/benkanellitsas"
