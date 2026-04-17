from apify_enricher import ApifyProfileRoute


_SAMPLE = {
    "firstName": "Alexis",
    "lastName": "Caesar",
    "headline": "Head of GTM at Bland",
    "about": "Building the future of voice AI. Previously at Google.",
    "location": {"linkedinText": "San Francisco, CA"},
    "currentPosition": [{
        "companyName": "Bland",
        "companyUniversalName": "bland-ai",
        "position": "Head of GTM",
    }],
    "experience": [
        {
            "companyName": "Bland",
            "companyUniversalName": "bland-ai",
            "position": "Head of GTM",
            "duration": "2024 - Present",
            "endDate": None,
        },
        {
            "companyName": "Google",
            "companyUniversalName": "google",
            "position": "PM",
            "duration": "2020 - 2024",
            "endDate": "2024-06",
        },
    ],
    "education": [
        {"schoolName": "Boston College", "degree": "BS"},
    ],
}


def test_normalize_profile_fields():
    route = ApifyProfileRoute()
    out = route._normalize(_SAMPLE)
    assert out["full_name"] == "Alexis Caesar"
    assert out["first_name"] == "Alexis"
    assert out["last_name"] == "Caesar"
    assert out["headline"] == "Head of GTM at Bland"
    assert out["about"].startswith("Building the future")
    assert out["current_title"] == "Head of GTM"
    assert out["current_company"] == "Bland"
    assert out["current_company_slug"] == "bland-ai"
    assert out["location"] == "San Francisco, CA"
    assert "Boston College" in out["schools"]
    assert out["is_boston_college_alum"] is True
    assert len(out["experience"]) == 2
    assert out["experience"][0]["company_slug"] == "bland-ai"
    assert out["experience"][0]["end_date"] in (None, "")


def test_normalize_empty_payload():
    route = ApifyProfileRoute()
    out = route._normalize({})
    assert out["full_name"] == ""
    assert out["current_company_slug"] == ""
    assert out["is_boston_college_alum"] is False


def test_normalize_no_bc():
    route = ApifyProfileRoute()
    data = dict(_SAMPLE)
    data["education"] = [{"schoolName": "Stanford University"}]
    out = route._normalize(data)
    assert out["is_boston_college_alum"] is False
    assert "Stanford University" in out["schools"]
