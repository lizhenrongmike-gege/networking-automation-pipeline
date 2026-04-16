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
