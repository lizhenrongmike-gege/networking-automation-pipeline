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


from discovery_api import _normalize_linkedin_url, _build_hm_queries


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
